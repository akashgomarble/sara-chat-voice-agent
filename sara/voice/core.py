"""Call logic with no audio and no vendor SDK in it.

What this owns:
  * what Sara actually SAID: only sentences that played are written to the shared event log
  * barge-in bookkeeping, "hello?" into a silence, idle check-in / hang-up
  * the greeting, reconnect-after-drop, calling back later
  * stage timestamps for the latency report
"""
from __future__ import annotations

import asyncio
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from .. import memory as M
from .. import messages as MSG
from .. import numbers
from .. import templates as T
from ..actor import UserActor
from ..brain import Brain, TurnResult
from ..config import Settings
from ..lang import script_ratio
from ..store import Event, Store

Speak = Callable[[str], Awaitable[None]]

RESUME_WINDOW_S = 30.0
_NUDGE = re.compile(r"^\W*(hello+|hallo|hi|hey|haan|han|suno|suniye|are you there|kya hua|हैलो|हेलो|हलो|सुनो|सुनिए|हाँ|हां|अरे)\W*$", re.I)


# ------------------------------------------------------------------------------------------------
@dataclass
class Sentence:
    display: str     # what goes in the log and the chat thread (₹16,607)
    spoken: str      # what TTS was given (solah hazaar chhe sau saat rupaye)


def spoken_prefix(sentences: list[Sentence], spoken_content: str) -> tuple[str, bool]:
    """Which part of Sara's reply was actually spoken?

    `spoken_content` is what the TTS side reports it played (the verbalised words). Whole sentences
    that were fully played are kept verbatim; the sentence cut by an interruption is kept up to the
    word it reached, in proportion. Returns (display_text, cut_short). Approximate by design: the cut
    point can be off by a few words, and we say so in the design note."""
    n = len(spoken_content.split())
    out: list[str] = []
    cut = False
    for s in sentences:
        w = max(len(s.spoken.split()), 1)
        if n >= w:
            out.append(s.display)
            n -= w
        else:
            cut = True
            if n > 0:
                words = s.display.split()
                k = max(1, round(len(words) * n / w))
                out.append(" ".join(words[:k]))
            break
    else:
        pass
    if len(out) < len(sentences):
        cut = True
    return " ".join(out).strip(), cut


def unspoken(sentences: list[Sentence], spoken_content: str) -> list[Sentence]:
    """The sentences that were not fully played, starting with the one that was cut (if any)."""
    n = len(spoken_content.split())
    for i, snt in enumerate(sentences):
        w = max(len(snt.spoken.split()), 1)
        if n >= w:
            n -= w
        else:
            return sentences[i:]
    return []


# ------------------------------------------------------------------------------------------------
class IdleMonitor:
    """Silence after Sara has finished: one check-in, then a polite hang-up. Clock is injectable."""

    def __init__(self, checkin_s: float, hangup_s: float, clock: Callable[[], float] = time.monotonic):
        self.checkin_s, self.hangup_s, self.clock = checkin_s, hangup_s, clock
        self.armed_at: float | None = None
        self.level = 0
        self.user_talking = False

    def activity(self) -> None:
        """The caller spoke (or Sara is speaking): not idle."""
        self.armed_at, self.level = None, 0

    def user_speaking(self) -> None:
        """The caller's voice is on the line (VAD). Never check in on, or hang up on, someone who is talking.
        (A real call: Sara said "Hello? I'm still here" over a caller mid-sentence, then hung up on them.)"""
        self.user_talking, self.armed_at, self.level = True, None, 0

    def user_quiet(self) -> None:
        """They stopped: silence is counted from NOW, not from when Sara last spoke."""
        self.user_talking = False
        self.armed_at = self.clock()

    def pause(self) -> None:
        """Sara is speaking: stop the clock but KEEP the level. (Using activity() here reset a check-in back to level 0,
        so Sara checked in every 7 s forever and never hung up. Found by the browser test.)"""
        self.armed_at = None

    def bot_done(self, keep_level: bool = False) -> None:
        """Sara finished speaking: start counting the caller's silence."""
        self.armed_at = self.clock()
        if not keep_level:
            self.level = 0

    def tick(self) -> str | None:
        if self.armed_at is None or self.user_talking:
            return None
        waited = self.clock() - self.armed_at
        if self.level == 0 and waited >= self.checkin_s:
            self.level, self.armed_at = 1, None        # re-armed by bot_done(keep_level=True) after the check-in is spoken
            return "checkin"
        if self.level == 1 and waited >= self.hangup_s:
            self.armed_at = None
            return "hangup"
        return None


# ------------------------------------------------------------------------------------------------
class CallSession:
    """One live call for one user. Shares the user's actor (lock, subscribers) and brain with chat."""

    def __init__(self, s: Settings, brain: Brain, actor: UserActor, store: Store, call_id: str | None = None,
                 clock: Callable[[], float] = time.monotonic, resumed: bool = False):
        self.resumed = resumed
        self.s, self.brain, self.actor, self.store = s, brain, actor, store
        self.user_id = actor.user_id
        self.thread_id = actor.thread_id             # a call lives INSIDE a thread: same history as that thread's chat
        self.call_id = call_id or uuid.uuid4().hex[:10]
        self.clock = clock
        self.unanswered: list[int] = []            # user event ids (voice utterances + chat typed during the call)
        self.covered: list[int] = []
        self.sentences: list[Sentence] = []
        self.idle = IdleMonitor(s.idle_checkin_s, s.idle_hangup_s, clock)
        self.marks: dict[str, float] = {}
        self.last_result: TurnResult | None = None
        self._resp_task: asyncio.Task | None = None
        self.responding = False
        self.bot_audio_started = False
        self.ended = False
        self.trigger_response: Callable[[], None] | None = None     # set by the pipeline: "start a turn now"
        self.turns_spoken = 0
        self._nudge_skip = False
        self.extra_faults: list[str] = []          # failures outside run_turn (e.g. the model was unreachable) for the next trace
        self.interruptions = 0
        self.fail_streak = 0                       # consecutive turns the model could not answer

    @property
    def gender(self) -> str:
        """How Sara speaks on this call (the profile's setting), read live so a change shows on the next line."""
        return self.store.get_profile(self.user_id).persona_gender

    def tts_voice(self) -> str:
        p = self.store.get_profile(self.user_id)
        return p.tts_voice or (self.s.tts_voice_male if p.persona_gender == "male" else self.s.tts_voice)

    # ---- lifecycle -------------------------------------------------------------------------------
    def greeting(self, resumed: bool = False, returning: bool = False) -> str:
        st = self.brain.lang_state(self.user_id)
        name = "reconnect" if resumed else ("greeting_back" if returning else "greeting")
        return T.line(name, st.reply_lang, st.reply_script, self.gender)

    async def start(self, resumed: bool = False) -> str:
        if not resumed:
            self.store.start_call(self.call_id, self.user_id, self.thread_id)
            self.store.add_event(self.user_id, "system", "system", "call started", kind="call_started", call_id=self.call_id, thread_id=self.thread_id)
        self.actor.call_hook = self.on_chat_message           # chat typed during the call is routed here
        self.actor.broadcast({"type": "call", "state": "started", "call_id": self.call_id, "thread_id": self.thread_id})
        returning = any(True for e in self.store.events(self.user_id) if e.kind == "call_ended")
        text = self.greeting(resumed, returning)
        self.begin_scripted(text)
        return text

    def begin_scripted(self, text: str) -> None:
        """A fixed line (greeting, check-in, filler): track it like a generated sentence so it is logged only if spoken."""
        self.sentences.append(Sentence(text, self._speakable(text)))

    def _speakable(self, display: str) -> str:
        st = self.brain.lang_state(self.user_id)
        lang = st.reply_lang
        script = "deva" if script_ratio(display) > 0.3 else "latin"
        return numbers.verbalise(display, lang, script)

    async def end(self, reason: str = "hangup") -> None:
        if self.ended:
            return
        self.ended = True
        self.cancel_response()
        if self.actor.call_hook == self.on_chat_message:
            self.actor.call_hook = None
        self.store.end_call(self.call_id, reason)
        self.store.add_event(self.user_id, "system", "system", f"call ended ({reason})", kind="call_ended", call_id=self.call_id, thread_id=self.thread_id)
        self.actor.broadcast({"type": "call", "state": "ended", "reason": reason, "call_id": self.call_id, "thread_id": self.thread_id})
        # memory + summary in the background, serialised with forget by the same per-user lock
        asyncio.create_task(self._finalise())

    async def _finalise(self) -> None:
        try:
            async with self.brain.mem_lock(self.user_id):
                await M.extract_memories(self.brain.llm, self.store, self.user_id)
                summary = await M.summarise_call(self.brain.llm, self.store, self.user_id, self.call_id)
            if summary:
                self.store.add_event(self.user_id, "system", "system", summary, kind="call_summary", call_id=self.call_id, thread_id=self.thread_id)
        except Exception:
            pass

    # ---- input -------------------------------------------------------------------------------------
    def mark(self, name: str, t: float | None = None, overwrite: bool = False) -> None:
        if overwrite:
            self.marks[name] = t if t is not None else self.clock()
        else:
            self.marks.setdefault(name, t if t is not None else self.clock())

    async def on_user_utterance(self, text: str) -> Event:
        text = text.strip()
        self.idle.activity()
        ev = self.store.get_event(self.store.add_event(
            self.user_id, "voice", "user", text, kind="utterance", call_id=self.call_id, thread_id=self.thread_id,
            meta=MSG.user_meta("voice", source="call", call_id=self.call_id, stt={"model": self.s.stt_model, "mode": self.s.stt_mode})))
        self.actor.broadcast({"type": "user", "id": ev.id, "channel": "voice", "text": text, "thread_id": self.thread_id, "message_id": ev.message_id})
        # "hello?" while Sara is still working on an answer is impatience, not a new question
        self._nudge_skip = bool(self.responding and not self.bot_audio_started and _NUDGE.match(text))
        if not self._nudge_skip:
            self.unanswered.append(ev.id)
        return ev

    async def on_chat_message(self, event_id: int) -> None:
        """A message typed in chat while the call is live: it becomes the call's next turn."""
        self.unanswered.append(event_id)
        if not self.responding and not self.bot_audio_started and self.trigger_response:
            self.trigger_response()

    def should_respond(self) -> bool:
        """False for a bare 'hello?' while an answer is already on its way (a filler is spoken instead)."""
        if self._nudge_skip:
            self._nudge_skip = False
            return False
        return bool(self.unanswered)

    # ---- the response -------------------------------------------------------------------------------
    async def respond(self, speak: Speak) -> TurnResult | None:
        ids = [i for i in self.unanswered]
        events = [e for e in (self.store.get_event(i) for i in ids) if e is not None and not e.redacted]
        if not events:
            return None
        self.covered = ids
        self.last_result = None                      # a failed turn must not inherit the previous turn's trace
        self.responding = True
        self.bot_audio_started = False
        self.sentences = []
        filler_task: asyncio.Task | None = None

        def fill(name: str) -> str:
            # read the language NOW: run_turn updates it from this very utterance, so a snapshot taken
            # before the turn would speak the previous language on a caller's first words
            st = self.brain.lang_state(self.user_id)
            return T.line(name, st.reply_lang, st.reply_script, self.gender)

        filler_speak: list[asyncio.Task] = []                 # a filler spoken from a sync callback must finish before the reply starts

        async def say(display: str) -> None:
            if filler_speak:
                await asyncio.gather(*filler_speak, return_exceptions=True)
                filler_speak.clear()
            sp = self._speakable(display)
            self.sentences.append(Sentence(display, sp))
            self.mark("first_sentence")
            await speak(sp)

        async def slow_llm_filler():
            await asyncio.sleep(self.s.llm_filler_after_s)
            if "first_sentence" not in self.marks:
                line = fill("filler")
                self.sentences.append(Sentence(line, self._speakable(line)))
                await speak(self._speakable(line))

        def on_event(name: str, data: dict) -> None:
            if name == "first_token" and filler_task:
                filler_task.cancel()
            if name == "tool_start":
                if filler_task:
                    filler_task.cancel()
                line = fill("filler_calc")
                self.sentences.append(Sentence(line, self._speakable(line)))
                filler_speak.append(asyncio.get_running_loop().create_task(speak(self._speakable(line))))

        self.mark("brain_start")
        filler_task = asyncio.create_task(slow_llm_filler())
        try:
            async with self.actor.lock:
                res = await self.brain.run_turn(self.user_id, "voice", events, call_id=self.call_id, on_sentence=say, on_event=on_event)
        except asyncio.CancelledError:
            # barge-in: a "one second, let me work that out" still queued would be spoken OVER the caller
            for t in filler_speak:
                t.cancel()
            raise
        finally:
            filler_task.cancel()
            self.responding = False
        self.last_result = res
        self.fail_streak = 0                                    # the model answered: the streak is over
        self.mark("brain_done")
        return res

    def note_failure(self, kind: str) -> None:
        """Something failed outside run_turn (model unreachable...). It is recorded on the next trace."""
        self.extra_faults.append(kind)
        self.fail_streak += 1

    def failure_line(self) -> tuple[str, bool]:
        """What to say when the model could not answer: one apology the first time, something different the second, and on the third in a
        row end the call (a line repeated forever helps nobody). Returns (line, hang_up_after)."""
        st = self.brain.lang_state(self.user_id)
        name = "error" if self.fail_streak <= 1 else ("error_again" if self.fail_streak == 2 else "error_giveup")
        return T.line(name, st.reply_lang, st.reply_script, self.gender), name == "error_giveup"

    def record_interruption(self, detect_ms: float | None, stop_ms: float | None) -> None:
        """Barge-in timings, on their own trace row (channel 'voice_event') so they never count as a turn:
        detect = caller starts speaking -> interruption fires; stop = interruption fires -> Sara's audio stops."""
        self.interruptions += 1
        data = {"interruption": {k: round(v, 1) for k, v in (("detect_ms", detect_ms), ("stop_ms", stop_ms)) if v is not None},
                "call_id": self.call_id}
        self.store.add_trace(f"int-{self.call_id}-{self.interruptions}", self.user_id, "voice_event", data)

    def cancel_response(self) -> None:
        if self._resp_task and not self._resp_task.done():
            self._resp_task.cancel()

    def hold_task(self, t: asyncio.Task) -> None:
        self._resp_task = t

    # ---- commit what was actually said ---------------------------------------------------------------
    def commit_spoken(self, spoken_content: str, interrupted: bool) -> Event | None:
        """The audio side says what it played. Only that goes in the shared log."""
        planned = " ".join(s.display for s in self.sentences)
        text, cut = spoken_prefix(self.sentences, spoken_content)
        self.sentences = []
        if not text:
            return None
        turn_id = uuid.uuid4().hex[:12]
        covered = [i for i in self.covered if i in self.unanswered]
        covers = [e.message_id for e in (self.store.get_event(i) for i in covered) if e]
        res = self.last_result or TurnResult()
        sid = self.store.add_event(
            self.user_id, "voice", "sara", text, kind="utterance", call_id=self.call_id,
            turn_id=turn_id, interrupted=cut or interrupted, thread_id=self.thread_id,
            parts=MSG.assistant_parts(res, text),
            meta=MSG.assistant_meta(res, channel="voice", turn_id=turn_id, covers=covers, gender=self.gender, call_id=self.call_id,
                                    tts={"model": self.s.tts_model, "voice": self.tts_voice(), "language": self.s.tts_language},
                                    planned=planned if planned.strip() != text.strip() else None, interrupted=cut or interrupted,
                                    stages=latency_stages(self.marks)))
        for i in covered:
            self.store.set_event_meta(i, meta={"answered_by": self.store.get_event(sid).message_id, "turn_id": turn_id})
        self.store.set_turn(covered, turn_id)
        self.unanswered = [i for i in self.unanswered if i not in covered]
        self.covered = []
        self.turns_spoken += 1
        tr = dict(self.last_result.trace) if self.last_result else {}
        tr.update(stages=latency_stages(self.marks), interrupted=cut or interrupted, call_id=self.call_id,
                  tools=[t["name"] for t in (self.last_result.tool_calls if self.last_result else [])])
        if self.extra_faults:
            tr["faults"] = list(tr.get("faults", [])) + self.extra_faults
            tr["degraded"] = True
            self.extra_faults = []
        self.store.add_trace(turn_id, self.user_id, "voice", tr)
        self.marks = {}
        self.actor.broadcast({"type": "sara", "id": sid, "turn_id": turn_id, "text": text, "bubbles": [text],
                              "channel": "voice", "interrupted": cut or interrupted, "thread_id": self.thread_id,
                              "message_id": self.store.get_event(sid).message_id,
                              "parts": self.store.get_event(sid).parts, "metadata": self.store.get_event(sid).meta})
        self.actor.kick_extraction()
        self.actor.kick_title()
        return self.store.get_event(sid)

    # ---- idle ------------------------------------------------------------------------------------------
    def idle_action(self) -> tuple[str, str] | None:
        """Called every ~0.5s while the call is up. Returns (action, line to speak) or None."""
        if self.responding or self.bot_audio_started or self.ended:
            return None
        act = self.idle.tick()
        st = self.brain.lang_state(self.user_id)
        if act == "checkin":
            return act, T.line("checkin", st.reply_lang, st.reply_script, self.gender)
        if act == "hangup":
            return act, T.line("idle_bye", st.reply_lang, st.reply_script, self.gender)
        return None


# ------------------------------------------------------------------------------------------------
def latency_stages(m: dict[str, float]) -> dict[str, float]:
    """Marks (seconds, monotonic) -> stage durations in ms. Missing marks give missing stages, never a guess."""
    def d(a: str, b: str):
        if a not in m or b not in m or m[b] < m[a]:       # a mark from another turn (barge-in, resume) would give a negative stage: say nothing
            return None
        return round((m[b] - m[a]) * 1000, 1)
    out = {
        "end_of_turn_ms": d("user_stopped", "turn_stopped"),      # silence the turn detector waited for
        "stt_final_ms": d("user_stopped", "stt_final"),
        "brain_first_sentence_ms": d("brain_start", "first_sentence"),
        "tts_first_audio_ms": d("first_sentence", "bot_started"),
        "user_stop_to_audio_ms": d("user_stopped", "bot_started"),   # the number a caller feels
        "turn_end_to_audio_ms": d("turn_stopped", "bot_started"),
    }
    return {k: v for k, v in out.items() if v is not None}
