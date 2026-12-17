"""ResilientLLM: deadlines, hedging, retry and fallback around any `LLM`, with one rule that matters most:

    COMMIT POINT = the first event handed to the caller.

Before it, a slow or failed attempt is invisible: we retry, hedge or fail over. After it, text may already
have been shown (chat) or spoken (voice), so a failure is never retried silently. It surfaces as
`StreamBroken` and the brain decides what to say.

Voice hedging: if no first event arrives by `llm_hedge_after_s`, a second attempt starts *alongside* the
first (not instead of it) and the first to produce an event wins; the loser is cancelled. A request that is
merely slow therefore costs nothing, and one that is hung is replaced before the caller notices. The cost is
a second request's input tokens on those turns.
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from typing import Awaitable, Callable

from .config import Settings
from .llm import LLM, LLMEvent, LLMUnavailable, StreamBroken

log = logging.getLogger("sara.llm")
_END = object()


class EmptyStream(Exception):
    """A backend finished without producing any event."""


def classify(e: BaseException) -> str:
    """'retry' (transient), 'failover' (this backend is unusable: auth), or 'fatal' (our bug: surface it)."""
    if isinstance(e, (asyncio.TimeoutError, TimeoutError, ConnectionError, EmptyStream)):
        return "retry"
    code = getattr(e, "status_code", None)
    if isinstance(code, int):
        if code in (401, 403):
            return "failover"
        if code in (408, 409, 425, 429) or code >= 500:
            return "retry"
        return "fatal"
    name = type(e).__name__.lower()
    if any(k in name for k in ("connection", "timeout", "overload", "disconnect", "unavailable", "ratelimit")):
        return "retry"
    return "fatal"


async def _anext(agen):
    try:
        return await agen.__anext__()
    except StopAsyncIteration:
        return _END


async def _discard(task: asyncio.Task | None, agen) -> None:
    """Stop a losing/abandoned attempt completely: its pending read AND its underlying request."""
    if task is not None and not task.done():
        task.cancel()
    if task is not None:
        try:
            await task
        except BaseException:
            pass
    try:
        await agen.aclose()
    except BaseException:
        pass


class ResilientLLM:
    def __init__(self, backends: list[LLM], s: Settings, *, sleep: Callable[[float], Awaitable] = asyncio.sleep,
                 clock: Callable[[], float] = time.monotonic, rng: Callable[[], float] = random.random):
        assert backends
        self.backends, self.s, self._sleep, self._clock, self._rng = backends, s, sleep, clock, rng

    # the brain reaches through to the SDK client for a few things (the eval judge); keep that working
    @property
    def client(self):
        return getattr(self.backends[0], "client")

    def _policy(self, role: str) -> dict:
        s, voice = self.s, role == "voice"
        return dict(first=s.llm_first_event_s_voice if voice else s.llm_first_event_s_chat,
                    stall=s.llm_stall_s_voice if voice else s.llm_stall_s_chat,
                    hedge=s.llm_hedge_after_s if voice else s.llm_hedge_after_s_chat,
                    attempts=max(1, s.llm_attempts))

    def _backoff(self) -> float:
        return self.s.llm_backoff_s * (0.5 + self._rng())

    # ------------------------------------------------------------------------------------------
    async def stream(self, *, role: str = "chat", **req):
        p = self._policy(role)
        t0 = self._clock()
        deadline = t0 + p["first"]
        hedge_at = t0 + p["hedge"] if p["hedge"] > 0 else None
        cands: dict[asyncio.Task, tuple[int, object]] = {}      # task -> (backend idx, agen)
        launched = 0
        meta: dict = {"role": role, "attempts": 0, "hedged": False, "backend": 0, "faults": []}

        def launch() -> None:
            nonlocal launched
            idx = min(launched, len(self.backends) - 1)
            agen = self.backends[idx].stream(role=role, **req)
            cands[asyncio.ensure_future(_anext(agen))] = (idx, agen)
            launched += 1
            meta["attempts"] = launched

        winner = None
        try:
            launch()
            while winner is None:
                now = self._clock()
                if now >= deadline:
                    meta["faults"].append("first_event_timeout")
                    raise LLMUnavailable(f"no first event within {p['first']:.1f}s ({launched} attempt(s); {', '.join(meta['faults']) or 'no error, the request just did not answer'})")
                timeout = deadline - now
                can_launch = launched < p["attempts"]
                if hedge_at is not None and can_launch:
                    timeout = min(timeout, max(0.0, hedge_at - now))
                done, _ = await asyncio.wait(set(cands), timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
                if not done:
                    if hedge_at is not None and can_launch and self._clock() >= hedge_at - 1e-9:
                        hedge_at = None
                        meta["hedged"] = True
                        meta["faults"].append("hedge")
                        launch()
                    continue
                for task in done:
                    idx, agen = cands.pop(task)
                    try:
                        ev = task.result()
                        if ev is _END:
                            raise EmptyStream("backend ended without output")
                    except asyncio.CancelledError:
                        raise
                    except Exception as e:
                        kind = classify(e)
                        if kind == "fatal":
                            raise
                        meta["faults"].append(f"{kind}:{type(e).__name__}")
                        log.warning("llm attempt failed (%s, backend %d): %r", kind, idx, e)
                        await _discard(None, agen)
                        if not cands:
                            if launched < p["attempts"]:
                                if kind == "retry":
                                    await self._sleep(self._backoff())
                                launch()
                            else:
                                raise LLMUnavailable(f"all {launched} attempt(s) failed: {e!r}") from e
                        continue
                    winner = (idx, agen, ev, task)
                    break
        except BaseException:
            for t, (_, g) in list(cands.items()):
                await _discard(t, g)
            cands.clear()
            if winner is not None:
                await _discard(None, winner[1])
            raise

        idx, agen, ev, _ = winner
        for t, (_, g) in list(cands.items()):                    # the loser of a hedge
            await _discard(t, g)
        cands.clear()
        meta["backend"] = idx
        meta["fallback_used"] = idx > 0
        meta["first_event_ms"] = round((self._clock() - t0) * 1000, 1)
        meta["backend_label"] = getattr(self.backends[idx], "label", type(self.backends[idx]).__name__)

        def tag(e: LLMEvent) -> LLMEvent:
            if e.kind == "done":
                e.meta = dict(meta)
            return e

        try:
            yield tag(ev)                                         # <- the commit point
            while True:
                try:
                    nxt = await asyncio.wait_for(_anext(agen), p["stall"])
                except asyncio.CancelledError:
                    raise
                except asyncio.TimeoutError as e:
                    raise StreamBroken(f"no event for {p['stall']:.1f}s mid-stream") from e
                except Exception as e:
                    raise StreamBroken(f"stream died mid-reply: {e!r}") from e
                if nxt is _END:
                    return
                yield tag(nxt)
        finally:
            await _discard(None, agen)                            # barge-in / cancel: the model request stops too

    # ------------------------------------------------------------------------------------------
    async def complete_json(self, *, system: str, user: str, max_tokens: int = 500) -> dict:
        n = max(1, self.s.llm_attempts)
        last: BaseException | None = None
        for k in range(n):
            backend = self.backends[min(k, len(self.backends) - 1)]
            try:
                return await asyncio.wait_for(backend.complete_json(system=system, user=user, max_tokens=max_tokens),
                                              self.s.llm_json_timeout_s)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                if classify(e) == "fatal":
                    raise
                last = e
                if k + 1 < n:
                    await self._sleep(self._backoff())
        raise LLMUnavailable(f"complete_json failed after {n} attempt(s): {last!r}") from last
