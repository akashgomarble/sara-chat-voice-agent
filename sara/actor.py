"""UserActor: the one place that decides WHEN Sara replies and what counts as replied.

Invariants (property-tested with a fake LLM in tests/test_actor.py):
  I1  every user chat message is covered by exactly one later Sara reply (same turn_id), never zero, never two
  I2  replies never commit out of order, and a cancelled draft leaves no Sara event behind
  I3  at most one Sara turn per user is generated at a time (across chat and voice)

Mechanics:
  * burst handling : a reply starts after `debounce_s` of quiet (typing counts as activity), but never
                     later than `debounce_max_s` after the first pending message
  * cancel         : a message that arrives while a draft is being generated discards the draft and the turn
                     restarts with ALL pending messages as one turn
  * starvation     : after `max_restarts` cancels the turn commits; newer messages become the next turn
  * commit         : synchronous (no await), so "is anything newer pending?" and "insert reply" are atomic
  * chat during a call: logged, and routed to the live call as its next turn instead of spawning a
                     parallel text reply. There is never a second Sara talking at once.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Awaitable, Callable

from . import memory as M
from . import messages as MSG
from . import templates as T
from . import titles as TITLES
from .brain import Brain, TurnResult
from .config import Settings
from .store import Event, Store

log = logging.getLogger("sara.actor")
Sub = Callable[[dict], None]


class UserActor:
    """The actor for ONE conversation: one (user, thread). Two threads of the same user are independent conversations."""

    def __init__(self, user_id: str, brain: Brain, store: Store, settings: Settings, thread_id: str | None = None):
        self.user_id, self.brain, self.store, self.s = user_id, brain, store, settings
        self.thread_id: str = store.ensure_thread(user_id, thread_id).thread_id
        self._stop_requested = False
        self.lock = asyncio.Lock()                 # I3: one Sara turn at a time
        self.pending: list[int] = []
        self.first_pending_ts: float | None = None
        self.last_msg_ts: float = 0.0
        self.restarts = 0
        self.epoch = 0
        self._timer: asyncio.Task | None = None
        self._runner: asyncio.Task | None = None
        self._gen: asyncio.Task | None = None
        self._restart_requested = False
        self._extractions: set[asyncio.Task] = set()
        self.subs: set[Sub] = set()
        self.call_hook: Callable[[int], Awaitable[None]] | None = None   # set by VoiceSession while a call is live
        self.cancelled_drafts = 0

    # ---- pub/sub to the UI ------------------------------------------------------------
    def subscribe(self, cb: Sub) -> Callable[[], None]:
        self.subs.add(cb)
        return lambda: self.subs.discard(cb)

    def broadcast(self, msg: dict) -> None:
        for cb in list(self.subs):
            try:
                cb(msg)
            except Exception:
                log.exception("subscriber failed")

    # ---- input --------------------------------------------------------------------------
    @property
    def busy(self) -> bool:
        """A reply is scheduled or being generated for this thread."""
        return bool(self.pending or self._timer is not None or (self._runner and not self._runner.done()))

    async def submit(self, text: str, channel: str = "chat", client_message_id: str | None = None, source: str = "api") -> int:
        """A user message arrives. Always persisted immediately; replying is scheduled.

        With `client_message_id` the call is idempotent: a retry of the same id returns the message that already exists, writes nothing
        and does NOT schedule a second reply."""
        now = time.monotonic()
        if client_message_id:
            dup = self.store.find_client_event(self.thread_id, client_message_id)
            if dup:
                return dup.id
        eid = self.store.add_event(self.user_id, channel, "user", text, thread_id=self.thread_id, client_id=client_message_id,
                                   meta=MSG.user_meta(channel, source=source))
        ev = self.store.get_event(eid)
        self.broadcast({"type": "user", "id": eid, "channel": channel, "text": text, "thread_id": self.thread_id, "message_id": ev.message_id})
        if channel == "chat" and self.call_hook is not None:
            await self.call_hook(eid)               # answered by voice as the call's next turn
            return eid
        self.pending.append(eid)
        self.last_msg_ts = now
        if self.first_pending_ts is None:
            self.first_pending_ts = now
        if self._gen is not None and not self._gen.done() and self.restarts < self.s.max_restarts:
            self._restart_requested = True
            self.restarts += 1
            self.cancelled_drafts += 1
            self._gen.cancel()
        self._schedule()
        return eid

    async def stop(self) -> bool:
        """Stop flow control: drop the draft being generated, forget what was pending (it stays in the thread, unanswered) and send nothing.
        Returns whether there was anything to stop."""
        had = self.busy
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self.pending.clear()
        self.first_pending_ts, self.restarts = None, 0
        if self._gen is not None and not self._gen.done():
            self._stop_requested = True
            self._gen.cancel()
        if self._runner is not None and not self._runner.done():
            try:
                await asyncio.wait_for(asyncio.shield(self._runner), 5.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                pass
        self.broadcast({"type": "typing", "on": False, "thread_id": self.thread_id})
        return had

    def typing(self) -> None:
        """Client says the user is typing: counts as activity, so Sara doesn't talk over a burst."""
        if self.pending and self._timer is not None:
            self.last_msg_ts = time.monotonic()
            self._schedule()

    # ---- scheduling ------------------------------------------------------------------------
    def _delay(self) -> float:
        elapsed = time.monotonic() - (self.first_pending_ts or time.monotonic())
        return max(0.0, min(self.s.debounce_s, self.s.debounce_max_s - elapsed))

    def _schedule(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
        self._timer = asyncio.create_task(self._after(self._delay()))

    async def _after(self, delay: float) -> None:
        await asyncio.sleep(delay)
        self._timer = None
        while self._runner is not None and not self._runner.done():
            await asyncio.wait([self._runner])
        if self.pending:
            self._runner = asyncio.create_task(self._turn_loop())

    async def _quiet_window(self) -> None:
        while True:
            wait = self.last_msg_ts + self.s.debounce_s - time.monotonic()
            capped = (time.monotonic() - (self.first_pending_ts or time.monotonic())) >= self.s.debounce_max_s
            if wait <= 0 or capped:
                return
            await asyncio.sleep(wait)

    # ---- the turn loop ------------------------------------------------------------------------
    async def _turn_loop(self) -> None:
        async with self.lock:
            while self.pending:
                ids = list(self.pending)
                events = [e for e in (self.store.get_event(i) for i in ids) if e is not None]
                self.epoch += 1
                self.broadcast({"type": "typing", "on": True})
                self._gen = asyncio.create_task(self._run_with_retry(events))
                try:
                    result = await self._gen
                except asyncio.CancelledError:
                    if self._stop_requested:                  # Stop: no reply, nothing pending, the loop ends cleanly
                        self._stop_requested = False
                        self._gen = None
                        break
                    if not self._restart_requested:
                        raise
                    self._restart_requested = False
                    self._gen = None
                    await self._quiet_window()
                    continue
                self._gen = None
                self._commit(ids, result)
            self.broadcast({"type": "typing", "on": False})

    async def _run_with_retry(self, events: list[Event]) -> TurnResult:
        last_err: Exception | None = None
        for _ in range(2):
            try:
                return await self.brain.run_turn(self.user_id, "chat", events)
            except asyncio.CancelledError:
                raise
            except Exception as e:              # vendor error, timeout...
                last_err = e
                log.warning("turn failed: %s", e)
        st = self.brain.lang_state(self.user_id)
        r = TurnResult(text=T.line("error", st.reply_lang, st.reply_script, self.store.get_profile(self.user_id).persona_gender), fallback=True)
        r.sentences = [r.text]
        r.degraded = True
        r.faults = ["llm_unavailable" if type(last_err).__name__ == "LLMUnavailable" else "turn_error"]
        r.trace = {"channel": "chat", "error": repr(last_err), "faults": r.faults, "degraded": True}
        return r

    def _commit(self, ids: list[int], result: TurnResult) -> None:
        """Synchronous on purpose: atomic with respect to every other coroutine."""
        turn_id = uuid.uuid4().hex[:12]
        text = result.text
        covers = [e.message_id for e in (self.store.get_event(i) for i in ids) if e]
        gender = self.store.get_profile(self.user_id).persona_gender
        sara_id = self.store.add_event(self.user_id, "chat", "sara", text, kind="msg", turn_id=turn_id,
                                       lang=result.trace.get("lang"), thread_id=self.thread_id,
                                       parts=MSG.assistant_parts(result, text),
                                       meta=MSG.assistant_meta(result, channel="chat", turn_id=turn_id, covers=covers, gender=gender))
        sara_ev = self.store.get_event(sara_id)
        self.store.set_turn(ids, turn_id)
        for i in ids:                                              # the user's messages know which reply answered them
            self.store.set_event_meta(i, meta={"answered_by": sara_ev.message_id, "turn_id": turn_id})
        self.pending = [i for i in self.pending if i not in ids]
        if not self.pending:
            self.first_pending_ts = None
            self.restarts = 0
        result.trace.update(cancelled_drafts_total=self.cancelled_drafts, covered=len(ids))
        self.store.add_trace(turn_id, self.user_id, "chat", result.trace)
        self.broadcast({"type": "sara", "id": sara_id, "turn_id": turn_id, "text": text, "bubbles": result.sentences or [text],
                        "channel": "chat", "covers": ids, "thread_id": self.thread_id, "message_id": sara_ev.message_id,
                        "covers_message_ids": covers, "parts": sara_ev.parts, "metadata": sara_ev.meta})
        t = asyncio.create_task(self._extract())
        self._extractions.add(t)
        t.add_done_callback(self._extractions.discard)
        self.kick_title()

    def kick_title(self) -> None:
        """Name the chat after the first exchange; once more after the third only if the opener was too short to name it ("go ahead")."""
        t = asyncio.create_task(self._title())
        self._extractions.add(t)
        t.add_done_callback(self._extractions.discard)

    async def _title(self) -> None:
        try:
            th = self.store.get_thread(self.thread_id)
            if not th or th.title_source == "user" or not getattr(self.s, "generate_titles", True):
                return
            if not th.memory:                         # "without memory" means nothing leaves the reply path: no extra model call, the first words stay
                return
            evs = [e for e in self.store.events(self.user_id, thread_id=self.thread_id, include_redacted=False)
                   if not e.archived and e.kind in ("msg", "utterance") and e.text]
            replies = sum(1 for e in evs if e.role == "sara")
            first_user = next((e.text for e in evs if e.role == "user"), "")
            vague = len(first_user.split()) <= 3                     # "go ahead", "hi": the first exchange says little
            if not (replies == 1 or (replies == 3 and vague)):       # one call per chat; a second only when the opener was too vague to name it
                return
            title = await TITLES.generate(self.brain.llm, evs)
            if title and self.store.set_generated_title(self.user_id, self.thread_id, title):
                self.broadcast({"type": "title", "thread_id": self.thread_id, "title": title})
        except Exception:
            log.exception("title failed")

    def kick_extraction(self) -> None:
        """Queue memory extraction (used by the voice session after each spoken turn)."""
        t = asyncio.create_task(self._extract())
        self._extractions.add(t)
        t.add_done_callback(self._extractions.discard)

    async def _extract(self) -> None:
        try:
            async with self.brain.mem_lock(self.user_id):
                n = await M.extract_memories(self.brain.llm, self.store, self.user_id)
            if n:
                self.broadcast({"type": "memories", "memories": [m.__dict__ for m in self.store.active_memories(self.user_id)]})
        except Exception:
            log.exception("extraction failed")

    # ---- test / shutdown helpers -----------------------------------------------------------------
    async def idle(self, timeout: float = 10.0) -> None:
        """Wait until nothing is pending, scheduled, generating or extracting."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            busy = (self.pending or self._timer is not None or (self._runner and not self._runner.done())
                    or any(not t.done() for t in self._extractions))
            if not busy:
                return
            await asyncio.sleep(0.01)
        raise TimeoutError("actor did not go idle")


class Hub:
    """One actor per (user, thread). `get(user)` means the user's ACTIVE thread; `get(user, thread_id)` means that thread, and raises
    ThreadAccessDenied for somebody else's (see Store.ensure_thread for the rules)."""

    def __init__(self, brain: Brain, store: Store, settings: Settings):
        self.brain, self.store, self.s = brain, store, settings
        self.actors: dict[tuple[str, str], UserActor] = {}

    def get(self, user_id: str, thread_id: str | None = None) -> UserActor:
        tid = self.store.ensure_thread(user_id, thread_id).thread_id
        key = (user_id, tid)
        if key not in self.actors:
            self.actors[key] = UserActor(user_id, self.brain, self.store, self.s, tid)
        return self.actors[key]

    def for_user(self, user_id: str) -> list[UserActor]:
        return [a for (u, _), a in self.actors.items() if u == user_id]
