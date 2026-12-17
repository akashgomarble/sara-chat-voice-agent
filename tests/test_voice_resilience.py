"""Voice: barge-in cancels everything Sara had queued, interruption timings are measured, a dead model is survivable."""
from __future__ import annotations

import asyncio

import pytest

pytest.importorskip("pipecat")

from pipecat.frames.frames import (BotStartedSpeakingFrame, BotStoppedSpeakingFrame, InterruptionFrame, VADUserStartedSpeakingFrame)
from pipecat.processors.frame_processor import FrameDirection

from sara.llm import LLMUnavailable
from sara.store import Store
from sara.voice import latency
from sara.voice.core import CallSession
from sara.voice.pipeline import SaraBrainProcessor

from .helpers import emi_handler, json_router


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


# ------------------------------------------------------------------------------------ queued fillers vs barge-in
async def test_barge_in_cancels_a_filler_that_has_not_played_yet(make_env):
    env = make_env(emi_handler(), json_handler=json_router(), llm_filler_after_s=5.0)
    session = CallSession(env.settings, env.brain, env.actor(), env.store)
    gate, started, cancelled = asyncio.Event(), [], []

    async def speak(text):                                   # TTS that is busy: nothing finishes until the gate opens
        started.append(text)
        try:
            await gate.wait()
        except asyncio.CancelledError:
            cancelled.append(text)
            raise

    await session.on_user_utterance("Mujhe 5 lakh ka loan chahiye 12% pe 3 saal ke liye, EMI kitni hogi?")
    task = asyncio.create_task(session.respond(speak))
    for _ in range(100):
        await asyncio.sleep(0.01)
        if started:
            break
    assert started, "the 'let me work that out' filler should have been handed to TTS"
    task.cancel()                                            # the caller talks over Sara
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0.05)
    assert cancelled == started                              # the queued filler was cancelled: it will not be spoken over the caller
    assert not session.responding


# ------------------------------------------------------------------------------------ interruption timings
def make_bp(env, clock):
    session = CallSession(env.settings, env.brain, env.actor(), env.store, clock=clock)
    return session, SaraBrainProcessor(session, on_hangup=lambda r: asyncio.sleep(0))


async def feed(bp, frame, direction=FrameDirection.DOWNSTREAM):
    await bp.process_frame(frame, direction)


async def test_time_to_detect_and_time_to_stop_are_measured(make_env):
    env = make_env(lambda c: "Ji. Batao.", json_handler=json_router())
    clock = Clock()
    session, bp = make_bp(env, clock)
    await feed(bp, BotStartedSpeakingFrame(), FrameDirection.UPSTREAM)
    clock.t += 5.0
    await feed(bp, VADUserStartedSpeakingFrame())            # the caller starts talking over Sara
    clock.t += 0.400
    await feed(bp, InterruptionFrame())                      # 2 words recognised: the interruption fires
    clock.t += 0.150
    await feed(bp, BotStoppedSpeakingFrame(), FrameDirection.UPSTREAM)      # her audio stops
    ev = env.store.traces("voice_event")
    assert len(ev) == 1 and ev[0]["data"]["interruption"] == {"detect_ms": 400.0, "stop_ms": 150.0}
    assert env.store.traces("voice") == []                   # a barge-in row is never counted as a turn


async def test_an_interruption_while_sara_is_silent_is_not_a_barge_in(make_env):
    env = make_env(lambda c: "Ji.", json_handler=json_router())
    clock = Clock()
    session, bp = make_bp(env, clock)
    await feed(bp, VADUserStartedSpeakingFrame())
    await feed(bp, InterruptionFrame())
    await feed(bp, BotStoppedSpeakingFrame(), FrameDirection.UPSTREAM)
    assert env.store.traces("voice_event") == []


async def test_a_new_utterance_settles_a_pending_interruption(make_env):
    env = make_env(lambda c: "Ji.", json_handler=json_router())
    clock = Clock()
    session, bp = make_bp(env, clock)
    await feed(bp, BotStartedSpeakingFrame(), FrameDirection.UPSTREAM)
    await feed(bp, InterruptionFrame())
    await feed(bp, BotStartedSpeakingFrame(), FrameDirection.UPSTREAM)     # Sara speaks again before any BotStopped arrived
    clock.t += 9
    await feed(bp, BotStoppedSpeakingFrame(), FrameDirection.UPSTREAM)
    assert env.store.traces("voice_event") == []             # no 9-second "time to stop" invented from an unrelated stop


# ------------------------------------------------------------------------------------ a dead model on a call
async def test_model_outage_on_a_call_speaks_an_honest_line_and_is_traced(make_env, monkeypatch):
    env = make_env(lambda c: "Ji.", json_handler=json_router(), llm_filler_after_s=5.0)
    session, bp = make_bp(env, Clock())
    spoken = []

    async def fake_speak(t):
        spoken.append(t)
    bp._speak = fake_speak

    async def dead(*a, **k):
        raise LLMUnavailable("no first event within 4.0s (2 attempt(s))")
    monkeypatch.setattr(env.brain, "run_turn", dead)
    from types import SimpleNamespace
    session.last_result = SimpleNamespace(trace={"faults": ["hedge"], "tools": ["calc_emi"]}, tool_calls=[{"name": "calc_emi"}])   # the PREVIOUS turn
    await session.on_user_utterance("Namaste Sara")
    bp._start_response()
    await bp.task
    assert spoken and spoken[0].startswith("Sorry")          # never dead air
    await feed(bp, BotStartedSpeakingFrame(), FrameDirection.UPSTREAM)
    bp.spoken.extend(spoken[0].split())                      # what the TTS tracker would report as played
    await feed(bp, BotStoppedSpeakingFrame(), FrameDirection.UPSTREAM)
    tr = env.store.traces("voice")[-1]["data"]
    assert tr["degraded"] and tr["faults"] == ["llm_unavailable"] and tr["tools"] == []     # nothing inherited from the previous turn


# ------------------------------------------------------------------------------------ the report
def test_report_has_barge_in_and_reliability_sections(tmp_path):
    db = str(tmp_path / "r.db")
    st = Store(db)
    st.add_trace("t1", "u1", "voice", {"stages": {"user_stop_to_audio_ms": 900}, "faults": ["hedge"], "degraded": False})
    st.add_trace("t2", "u1", "voice", {"stages": {"user_stop_to_audio_ms": 1500}, "faults": ["stream_broken", "retry"], "degraded": False})
    st.add_trace("t3", "u1", "voice", {"stages": {"user_stop_to_audio_ms": 1000}, "faults": ["llm_unavailable"], "degraded": True})
    st.add_trace("t4", "u1", "chat", {"faults": []})
    st.add_trace("i1", "u1", "voice_event", {"interruption": {"detect_ms": 420, "stop_ms": 130}})
    st.add_trace("i2", "u1", "voice_event", {"interruption": {"detect_ms": 520, "stop_ms": 170}})
    r = latency.resilience(st.traces("voice") + st.traces("chat"))
    assert r["turns"] == 4 and r["with_fault"] == 3 and r["recovered"] == 2 and r["degraded"] == 1
    assert r["kinds"]["hedge"] == 1 and r["kinds"]["llm_unavailable"] == 1
    out = latency.report(db)
    assert "[barge-in] n=2" in out and "[model reliability]" in out and "2 recovered" in out and "1 ended on a recovery line" in out
