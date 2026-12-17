"""The Pipecat adapter against the real Pipecat frame machinery, with no network and no audio."""
from __future__ import annotations

import asyncio

import pytest

pytest.importorskip("pipecat")

from pipecat.frames.frames import (BotStartedSpeakingFrame, BotStoppedSpeakingFrame, InterruptionFrame, LLMContextFrame,
                                   TranscriptionFrame, TTSSpeakFrame, TTSTextFrame)
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection
from pipecat.tests.utils import run_test

from sara.voice.core import CallSession
from sara.voice.pipeline import BargeInStart, SaraBrainProcessor, SpokenTracker, _last_user_text, build_user_params

from .helpers import json_router


def ctx_frame(text):
    return LLMContextFrame(LLMContext([{"role": "user", "content": text}]))


def test_last_user_text_handles_string_and_parts():
    assert _last_user_text(LLMContext([{"role": "user", "content": " namaste "}])) == "namaste"
    assert _last_user_text(LLMContext([{"role": "user", "content": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]}])) == "a b"
    assert _last_user_text(LLMContext([])) == ""


def test_default_turn_end_is_a_plain_silence_timeout(settings):
    from pipecat.turns.user_stop.speech_timeout_user_turn_stop_strategy import SpeechTimeoutUserTurnStopStrategy
    p = build_user_params(settings)
    assert isinstance(p.user_turn_strategies.stop[0], SpeechTimeoutUserTurnStopStrategy)


def test_user_params_build_with_real_vad_and_smart_turn(settings):
    p = build_user_params(settings.with_(smart_turn=True))
    assert p.vad_analyzer is not None and len(p.user_turn_strategies.start) == 2 and len(p.user_turn_strategies.stop) == 1
    assert isinstance(p.user_turn_strategies.start[0], BargeInStart)


@pytest.fixture
def call_env(make_env):
    return make_env(lambda c: "Ji, bilkul. Batao kya chahiye?", json_handler=json_router(), llm_filler_after_s=5.0)


async def test_user_turn_becomes_tts_sentences(call_env):
    session = CallSession(call_env.settings, call_env.brain, call_env.actor(), call_env.store)
    bp = SaraBrainProcessor(session, on_hangup=lambda r: asyncio.sleep(0))
    down, _ = await run_test(bp, frames_to_send=[ctx_frame("mujhe loan chahiye"), _sleep(0.4)], ignore_start=True)
    said = [f.text for f in down if isinstance(f, TTSSpeakFrame)]
    assert said == ["Ji bilkul", "Batao kya chahiye"] or said[0].startswith("Ji")
    assert not any(isinstance(f, LLMContextFrame) for f in down)                    # consumed, never forwarded
    users = [e for e in call_env.store.events("u1") if e.role == "user"]
    assert users and users[0].channel == "voice"
    assert not [e for e in call_env.store.events("u1") if e.role == "sara"]         # nothing logged until it is actually played


async def test_played_text_is_what_gets_logged(call_env):
    session = CallSession(call_env.settings, call_env.brain, call_env.actor(), call_env.store)
    bp = SaraBrainProcessor(session, on_hangup=lambda r: asyncio.sleep(0))
    await run_test(bp, frames_to_send=[ctx_frame("loan chahiye"), _sleep(0.3)], ignore_start=True)
    bp.spoken.extend(["Ji", "bilkul", "Batao", "kya", "chahiye"])
    await bp.process_frame(BotStartedSpeakingFrame(), FrameDirection.UPSTREAM)
    await bp.process_frame(BotStoppedSpeakingFrame(), FrameDirection.UPSTREAM)
    sara = [e for e in call_env.store.events("u1") if e.role == "sara"]
    assert len(sara) == 1 and sara[0].text == "Ji, bilkul. Batao kya chahiye?" and not sara[0].interrupted


async def test_interruption_logs_only_what_played_and_keeps_user_turn_open(call_env):
    session = CallSession(call_env.settings, call_env.brain, call_env.actor(), call_env.store)
    bp = SaraBrainProcessor(session, on_hangup=lambda r: asyncio.sleep(0))
    await run_test(bp, frames_to_send=[ctx_frame("loan chahiye"), _sleep(0.3)], ignore_start=True)
    await bp.process_frame(BotStartedSpeakingFrame(), FrameDirection.UPSTREAM)
    bp.spoken.extend(["Ji", "bilkul"])
    await bp.process_frame(InterruptionFrame(), FrameDirection.DOWNSTREAM)
    sara = [e for e in call_env.store.events("u1") if e.role == "sara"]
    assert len(sara) == 1 and sara[0].text == "Ji, bilkul." and sara[0].interrupted


async def test_tracker_collects_tts_text(call_env):
    session = CallSession(call_env.settings, call_env.brain, call_env.actor(), call_env.store)
    bp = SaraBrainProcessor(session, on_hangup=lambda r: asyncio.sleep(0))
    tr = SpokenTracker(bp)
    await run_test(tr, frames_to_send=[TTSTextFrame("namaste", text_type="sentence")], ignore_start=True)
    assert bp.spoken == ["namaste"]


def _sleep(s):
    from pipecat.tests.utils import SleepFrame
    return SleepFrame(sleep=s)


# ---- a gap between two sentences is not the end of the turn (found by the loopback test: Sara's 2nd sentence was dropped) ----
async def test_two_sentence_reply_is_committed_once_with_both_sentences(make_env):
    env = make_env(lambda c: "Ji, bilkul. Batao kya chahiye?", json_handler=json_router(), llm_filler_after_s=5.0)
    session = CallSession(env.settings, env.brain, env.actor(), env.store)
    bp = SaraBrainProcessor(session, on_hangup=lambda r: asyncio.sleep(0))
    await run_test(bp, frames_to_send=[ctx_frame("loan chahiye"), _sleep(0.3)], ignore_start=True)
    await bp.process_frame(BotStartedSpeakingFrame(), FrameDirection.UPSTREAM)
    bp.spoken.extend(["Ji", "bilkul"])                                       # sentence 1 played ...
    await bp.process_frame(BotStoppedSpeakingFrame(), FrameDirection.UPSTREAM)   # ... TTS paused before sentence 2
    assert not [e for e in env.store.events("u1") if e.role == "sara"]       # nothing committed yet: words are still queued
    await bp.process_frame(BotStartedSpeakingFrame(), FrameDirection.UPSTREAM)
    bp.spoken.extend(["Batao", "kya", "chahiye"])
    await bp.process_frame(BotStoppedSpeakingFrame(), FrameDirection.UPSTREAM)
    sara = [e for e in env.store.events("u1") if e.role == "sara"]
    assert len(sara) == 1 and sara[0].text == "Ji, bilkul. Batao kya chahiye?" and not sara[0].interrupted


async def test_if_the_second_sentence_never_comes_the_grace_timer_commits_the_first_as_cut(make_env):
    env = make_env(lambda c: "Ji, bilkul. Batao kya chahiye?", json_handler=json_router(), llm_filler_after_s=5.0)
    session = CallSession(env.settings, env.brain, env.actor(), env.store)
    bp = SaraBrainProcessor(session, on_hangup=lambda r: asyncio.sleep(0))
    bp.GRACE_S = 0.05
    await run_test(bp, frames_to_send=[ctx_frame("loan chahiye"), _sleep(0.3)], ignore_start=True)
    await bp.process_frame(BotStartedSpeakingFrame(), FrameDirection.UPSTREAM)
    bp.spoken.extend(["Ji", "bilkul"])
    await bp.process_frame(BotStoppedSpeakingFrame(), FrameDirection.UPSTREAM)
    await asyncio.sleep(0.2)
    sara = [e for e in env.store.events("u1") if e.role == "sara"]
    assert len(sara) == 1 and sara[0].text == "Ji, bilkul." and sara[0].interrupted     # honest: only what was heard, marked as cut


async def test_sara_starting_to_speak_does_not_reset_the_idle_level(make_env):
    env = make_env(lambda c: "Ji.", json_handler=json_router())
    session = CallSession(env.settings, env.brain, env.actor(), env.store)
    bp = SaraBrainProcessor(session, on_hangup=lambda r: asyncio.sleep(0))
    session.idle.level = 1                                     # a check-in was just issued
    await bp.process_frame(BotStartedSpeakingFrame(), FrameDirection.UPSTREAM)
    assert session.idle.level == 1


# ================= found in a REAL call (a person, not a synthetic caller) =================
from unittest.mock import AsyncMock

from pipecat.frames.frames import TranscriptionFrame as _TF, VADUserStartedSpeakingFrame, VADUserStoppedSpeakingFrame


async def test_the_callers_voice_stops_the_idle_clock_and_cancels_a_queued_goodbye(make_env):
    env = make_env(lambda c: "Ji.", json_handler=json_router())
    clock = type("C", (), {"t": 100.0, "__call__": lambda self: self.t})()
    session = CallSession(env.settings, env.brain, env.actor(), env.store, clock=clock)
    bp = SaraBrainProcessor(session, on_hangup=lambda r: asyncio.sleep(0))
    bp.hangup_pending = True
    session.idle.level, session.idle.armed_at = 1, 90.0                    # a check-in was issued; the goodbye is due soon
    await bp.process_frame(VADUserStartedSpeakingFrame(), FrameDirection.DOWNSTREAM)
    assert bp.hangup_pending is False and session.idle.level == 0
    clock.t = 400.0                                                        # a long monologue: still no check-in over them
    assert session.idle_action() is None
    await bp.process_frame(VADUserStoppedSpeakingFrame(), FrameDirection.DOWNSTREAM)
    clock.t = 400.0 + session.s.idle_checkin_s + 0.1                       # silence is counted from when THEY stopped
    act = session.idle_action()
    assert act and act[0] == "checkin"


# ============ barge-in, merging, false interruptions: the second real call (Sara talked over the caller, then answered each turn in turn) ============
from unittest.mock import AsyncMock

from sara.voice.core import Sentence


def _strategy(confirm_s=0.05):
    st = BargeInStart(confirm_s=confirm_s)
    st.report_user_turn_started = AsyncMock()
    return st


async def test_with_sara_silent_the_callers_voice_starts_the_turn_at_once():
    st = _strategy()
    await st.process_frame(VADUserStartedSpeakingFrame())
    st.report_user_turn_started.assert_awaited_once()


async def test_with_sara_speaking_the_voice_must_last_before_she_is_cut_off():
    st = _strategy(0.05)
    await st.process_frame(BotStartedSpeakingFrame())
    await st.process_frame(VADUserStartedSpeakingFrame())
    st.report_user_turn_started.assert_not_awaited()                       # not yet: could be a cough
    await asyncio.sleep(0.12)
    st.report_user_turn_started.assert_awaited_once()                      # it lasted: this is the caller talking over her


async def test_a_short_sound_while_sara_speaks_does_not_interrupt():
    st = _strategy(0.2)
    await st.process_frame(BotStartedSpeakingFrame())
    await st.process_frame(VADUserStartedSpeakingFrame())
    await st.process_frame(VADUserStoppedSpeakingFrame())                  # over before the confirm time
    await asyncio.sleep(0.3)
    st.report_user_turn_started.assert_not_awaited()


def _bp(make_env, **over):
    env = make_env(lambda c: "Ji, bilkul.", json_handler=json_router(), llm_filler_after_s=5.0, **over)
    session = CallSession(env.settings, env.brain, env.actor(), env.store)
    bp = SaraBrainProcessor(session, on_hangup=lambda r: asyncio.sleep(0))
    said: list[str] = []

    async def fake_speak(t):
        said.append(t)
    bp._speak = fake_speak
    return env, session, bp, said


async def _interrupt_mid_reply(session, bp):
    session.sentences = [Sentence("Ek do.", "ek do"), Sentence("Teen char.", "teen char"), Sentence("Paanch chhe.", "paanch chhe")]
    bp.spoken[:] = ["ek", "do"]
    bp.bot_speaking = True
    session.bot_audio_started = True
    await bp.process_frame(InterruptionFrame(), FrameDirection.DOWNSTREAM)


async def test_a_new_turn_while_a_reply_is_still_being_drafted_is_merged_into_one_reply(make_env):
    env, session, bp, said = _bp(make_env)
    env.llm.delay = 0.08                                                   # the model is slow: the first reply is still a draft
    await bp.process_frame(ctx_frame("mujhe loan chahiye"), FrameDirection.DOWNSTREAM)
    await asyncio.sleep(0.05)
    await bp.process_frame(ctx_frame("paanch lakh ka loan chahiye"), FrameDirection.DOWNSTREAM)     # said before she spoke a word
    await asyncio.sleep(1.0)
    assert len([c for c in env.llm.calls]) == 2 and said == ["Ji, bilkul."]      # ONE reply was spoken, not two in a row
    assert "mujhe loan chahiye" in env.llm.calls[-1].user_specific and "paanch lakh ka loan chahiye" in env.llm.calls[-1].user_specific


async def test_something_said_while_she_was_talking_is_answered_once_after_she_finishes(make_env):
    env, session, bp, said = _bp(make_env)
    first = env.store.get_event(env.store.add_event("u1", "voice", "user", "mujhe loan chahiye", kind="utterance"))
    late = env.store.get_event(env.store.add_event("u1", "voice", "user", "aur ek baat", kind="utterance"))
    session.unanswered, session.covered = [late.id], []                     # arrived during her reply, not covered by it
    session.sentences = [Sentence("Ji.", "ji")]
    bp.spoken[:] = ["ji"]
    session.bot_audio_started, bp.brain_done = True, True
    await bp._maybe_commit()
    await asyncio.sleep(0.4)
    assert said and "aur ek baat" in env.llm.calls[-1].user_specific        # answered, once, in one go


async def test_a_haan_over_her_does_not_stop_her_for_good_she_resumes(make_env):
    env, session, bp, said = _bp(make_env)
    await _interrupt_mid_reply(session, bp)
    assert bp._resume is not None and [x.display for x in bp._resume.sentences] == ["Teen char.", "Paanch chhe."]
    await bp.process_frame(ctx_frame("haan"), FrameDirection.DOWNSTREAM)
    assert said == ["teen char", "paanch chhe"]                              # she carried on with what the caller had not heard
    assert [e for e in env.store.events("u1") if e.role == "user"] == []     # and the "haan" was not treated as a request


async def test_real_words_after_an_interruption_are_answered_not_resumed(make_env):
    env, session, bp, said = _bp(make_env)
    await _interrupt_mid_reply(session, bp)
    await bp.process_frame(ctx_frame("ruko, pehle EMI batao"), FrameDirection.DOWNSTREAM)
    await asyncio.sleep(0.3)
    assert "teen char" not in said and bp._resume is None
    assert [e.text for e in env.store.events("u1") if e.role == "user"] == ["ruko, pehle EMI batao"]


async def test_an_interruption_followed_by_silence_is_a_false_alarm_and_she_resumes(make_env):
    env, session, bp, said = _bp(make_env, false_interrupt_s=0.15)
    await _interrupt_mid_reply(session, bp)                                  # a cough: no words ever follow
    await asyncio.sleep(0.6)
    assert said == ["teen char", "paanch chhe"]


async def test_she_does_not_resume_while_the_caller_is_still_speaking(make_env):
    env, session, bp, said = _bp(make_env, false_interrupt_s=0.15)
    await _interrupt_mid_reply(session, bp)
    await bp.process_frame(VADUserStartedSpeakingFrame(), FrameDirection.DOWNSTREAM)     # a long sentence, transcript not here yet
    await asyncio.sleep(0.6)
    assert said == []


async def test_a_yes_in_her_last_sentence_is_an_answer_not_a_backchannel(make_env):
    env, session, bp, said = _bp(make_env)
    session.sentences = [Sentence("Ek do.", "ek do"), Sentence("Kya yeh sahi hai?", "kya yeh sahi hai")]
    bp.spoken[:] = ["ek", "do", "kya", "yeh"]                                # cut inside the LAST sentence: nothing whole is left to resume
    bp.bot_speaking = True
    session.bot_audio_started = True
    await bp.process_frame(InterruptionFrame(), FrameDirection.DOWNSTREAM)
    assert not bp._resume_ok()
    await bp.process_frame(ctx_frame("haan"), FrameDirection.DOWNSTREAM)
    await asyncio.sleep(0.3)
    assert [e.text for e in env.store.events("u1") if e.role == "user"] == ["haan"]       # the read-back confirmation is not lost


async def test_her_own_voice_coming_back_is_not_treated_as_the_caller(make_env):
    env, session, bp, said = _bp(make_env)
    bp._recent_said.append((session.clock(), "आपकी EMI ₹16,607 होगी तीन साल में कुल चुकाएंगे"))
    bp.bot_speaking = True
    await bp.process_frame(ctx_frame("तीन साल में कुल चुकाएंगे"), FrameDirection.DOWNSTREAM)
    await asyncio.sleep(0.2)
    assert [e for e in env.store.events("u1") if e.role == "user"] == [] and said == []


async def test_a_half_sentence_waits_a_moment_for_the_rest(make_env):
    env, session, bp, said = _bp(make_env, patience_s=0.3)
    await bp.process_frame(ctx_frame("EMI का।"), FrameDirection.DOWNSTREAM)
    await asyncio.sleep(0.12)
    assert said == []                                                        # not answered yet: it obviously is not finished
    await asyncio.sleep(0.8)
    assert said                                                              # nothing more came: now she answers


async def test_more_speech_during_the_wait_cancels_it_and_joins_the_sentence(make_env):
    env, session, bp, said = _bp(make_env, patience_s=0.3)
    await bp.process_frame(ctx_frame("mujhe tumse poochna hai ki"), FrameDirection.DOWNSTREAM)
    await asyncio.sleep(0.1)
    await bp.process_frame(VADUserStartedSpeakingFrame(), FrameDirection.DOWNSTREAM)    # they carry on
    await asyncio.sleep(0.5)
    assert said == []                                                        # she did not answer the fragment


async def test_a_finished_request_is_answered_without_waiting(make_env):
    env, session, bp, said = _bp(make_env, patience_s=5.0)
    await bp.process_frame(ctx_frame("EMI kitni hogi?"), FrameDirection.DOWNSTREAM)
    await asyncio.sleep(0.4)
    assert said


async def test_a_short_haan_over_her_that_never_interrupted_is_not_a_question(make_env):
    env, session, bp, said = _bp(make_env)
    session.sentences = [Sentence("Ek do.", "ek do"), Sentence("Teen char.", "teen char"), Sentence("Paanch.", "paanch")]
    bp.spoken[:] = ["ek", "do"]
    bp.bot_speaking = True
    await bp.process_frame(VADUserStartedSpeakingFrame(), FrameDirection.DOWNSTREAM)       # began while she had more to say
    await bp.process_frame(VADUserStoppedSpeakingFrame(), FrameDirection.DOWNSTREAM)       # too short to interrupt her
    await bp.process_frame(ctx_frame("haan"), FrameDirection.DOWNSTREAM)
    await asyncio.sleep(0.3)
    assert [e for e in env.store.events("u1") if e.role == "user"] == [] and said == []


async def test_a_haan_after_she_finished_asking_is_an_answer(make_env):
    env, session, bp, said = _bp(make_env)
    session.sentences = [Sentence("Kya yeh sahi hai?", "kya yeh sahi hai")]
    bp.spoken[:] = ["kya", "yeh", "sahi", "hai"]
    bp.bot_speaking = False                                                                   # she has finished
    await bp.process_frame(VADUserStartedSpeakingFrame(), FrameDirection.DOWNSTREAM)
    await bp.process_frame(ctx_frame("haan"), FrameDirection.DOWNSTREAM)
    await asyncio.sleep(0.3)
    assert [e.text for e in env.store.events("u1") if e.role == "user"] == ["haan"]


async def test_a_haan_while_she_speaks_her_last_sentence_is_also_an_answer(make_env):
    env, session, bp, said = _bp(make_env)
    session.sentences = [Sentence("Ek do.", "ek do"), Sentence("Kya yeh sahi hai?", "kya yeh sahi hai")]
    bp.spoken[:] = ["ek", "do", "kya"]
    bp.bot_speaking, bp.brain_done = True, True
    await bp.process_frame(VADUserStartedSpeakingFrame(), FrameDirection.DOWNSTREAM)          # over the tail of her question
    await bp.process_frame(ctx_frame("haan"), FrameDirection.DOWNSTREAM)
    await asyncio.sleep(0.3)
    assert [e.text for e in env.store.events("u1") if e.role == "user"] == ["haan"]            # the read-back confirmation survives
