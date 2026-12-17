"""Voice logic with no audio: what counts as 'said', barge-in bookkeeping, idle, resume, latency math."""
from __future__ import annotations

import asyncio

import pytest

from sara.voice.core import CallSession, IdleMonitor, Sentence, latency_stages, spoken_prefix
from sara.voice.latency import pct, summarise

from .helpers import emi_handler, json_router


# ---- spoken_prefix: only what played is logged ------------------------------------------------------
S = [Sentence("Ji, bilkul.", "Ji bilkul"), Sentence("Aapki EMI ₹16,607 hogi.", "Aapki EMI solah hazaar chhe sau saat rupaye hogi"),
     Sentence("Aur kuch?", "Aur kuch")]


def test_all_spoken():
    text, cut = spoken_prefix(S, "Ji bilkul Aapki EMI solah hazaar chhe sau saat rupaye hogi Aur kuch")
    assert text == "Ji, bilkul. Aapki EMI ₹16,607 hogi. Aur kuch?" and not cut


def test_cut_after_first_sentence():
    text, cut = spoken_prefix(S, "Ji bilkul")
    assert text == "Ji, bilkul." and cut


def test_cut_mid_second_sentence_keeps_display_words_not_spoken_words():
    text, cut = spoken_prefix(S, "Ji bilkul Aapki EMI")
    assert cut and text.startswith("Ji, bilkul. Aapki") and "16,607" not in text     # the number was not reached, so it is not claimed


def test_nothing_spoken():
    assert spoken_prefix(S, "") == ("", True)


# ---- idle monitor ---------------------------------------------------------------------------------------
def test_idle_checkin_then_hangup():
    t = [0.0]
    m = IdleMonitor(7, 10, clock=lambda: t[0])
    assert m.tick() is None                         # not armed while Sara is speaking
    m.bot_done()
    t[0] = 6.9; assert m.tick() is None
    t[0] = 7.0; assert m.tick() == "checkin"
    m.bot_done(keep_level=True)                     # the check-in finished playing
    t[0] = 16.9; assert m.tick() is None
    t[0] = 17.0; assert m.tick() == "hangup"


def test_idle_reset_by_caller():
    t = [0.0]
    m = IdleMonitor(7, 10, clock=lambda: t[0])
    m.bot_done(); t[0] = 8; assert m.tick() == "checkin"
    m.bot_done(keep_level=True); m.activity()
    assert m.level == 0 and m.tick() is None


# ---- latency math -----------------------------------------------------------------------------------------
def test_stages_only_from_measured_marks():
    m = {"user_stopped": 1.0, "turn_stopped": 1.3, "brain_start": 1.3, "first_sentence": 1.9, "bot_started": 2.2}
    st = latency_stages(m)
    assert st["user_stop_to_audio_ms"] == 1200 and st["brain_first_sentence_ms"] == 600 and st["tts_first_audio_ms"] == 300
    assert "stt_final_ms" not in st                  # never measured, never invented


def test_percentiles():
    assert pct([1, 2, 3, 4, 5], .5) == 3 and pct([10], .9) == 10
    g = summarise([{"data": {"stages": {"user_stop_to_audio_ms": 900}, "tools": []}}])
    assert g["no_tool"]["user_stop_to_audio_ms"] == [900]


# ---- a call session end to end (no audio) ------------------------------------------------------------------
class Spoken:
    def __init__(self):
        self.lines = []

    async def __call__(self, t):
        self.lines.append(t)


@pytest.fixture
def call_env(make_env):
    env = make_env(lambda c: "Ji, bilkul. Batao kya chahiye?", json_handler=json_router(), llm_filler_after_s=5.0)
    return env


def new_session(env, **kw):
    return CallSession(env.settings, env.brain, env.actor(), env.store, **kw)


async def test_greeting_is_logged_only_when_spoken(call_env):
    s = new_session(call_env)
    await s.start()
    assert not [e for e in call_env.store.events("u1") if e.role == "sara"]       # queued, not yet played
    ev = s.commit_spoken(s.sentences[-1].spoken, False)
    assert ev and ev.channel == "voice" and not ev.interrupted


async def test_turn_logs_only_the_played_part_and_marks_interrupted(call_env):
    s = new_session(call_env)
    await s.on_user_utterance("mujhe loan chahiye")
    assert s.should_respond()
    spoken = Spoken()
    await s.respond(spoken)
    assert len(spoken.lines) == 2                                                   # voice limit: two sentences
    ev = s.commit_spoken(spoken.lines[0], True)                                     # caller cut in after sentence one
    assert ev.interrupted and ev.text == "Ji, bilkul."
    assert s.unanswered == []                                                       # the user turn counts as answered


async def test_interrupted_draft_leaves_user_turn_unanswered_for_the_restart(call_env):
    s = new_session(call_env)
    await s.on_user_utterance("pehle ye")
    await s.respond(Spoken())
    s.sentences = []                                                                # barge-in cancelled the draft before anything played
    await s.on_user_utterance("nahi ruko, ye batao")
    assert len(s.unanswered) == 2                                                   # one reply must cover both utterances


async def test_hello_while_sara_is_thinking_is_not_a_new_question(call_env):
    s = new_session(call_env)
    await s.on_user_utterance("emi batao")
    s.responding = True                                                             # brain working, no audio yet
    await s.on_user_utterance("hello?")
    assert not s.should_respond() and len(s.unanswered) == 1


async def test_hello_into_silence_gets_an_answer(call_env):
    s = new_session(call_env)
    await s.on_user_utterance("hello?")
    assert s.should_respond()


async def test_chat_typed_during_call_is_routed_to_the_call(call_env):
    s = new_session(call_env)
    fired = []
    s.trigger_response = lambda: fired.append(1)
    await s.start()
    actor = call_env.actor()
    await actor.submit("ye number bhi likh lo: 98765", "chat")
    assert fired and len(s.unanswered) == 1
    await s.end()
    assert actor.call_hook is None


async def test_end_writes_event_summary_and_releases_hook(call_env):
    s = new_session(call_env)
    await s.start()
    await s.on_user_utterance("namaste")
    await s.end("hangup")
    await asyncio.sleep(0.1)
    kinds = [e.kind for e in call_env.store.events("u1")]
    assert "call_started" in kinds and "call_ended" in kinds
    assert call_env.store._q("SELECT ended_at FROM calls WHERE call_id=?", (s.call_id,)).fetchone()["ended_at"]


async def test_emi_on_a_call_reads_back_before_computing(make_env):
    env = make_env(emi_handler(), json_handler=json_router())
    s = new_session(env)
    await s.on_user_utterance("paanch lakh ka loan, barah percent, teen saal")
    spoken = Spoken()
    res = await s.respond(spoken)
    assert res.tool_calls and res.tool_calls[0]["name"] == "calc_emi"
    assert not any("16,607" in l or "16607" in l for l in spoken.lines)             # voice-heard numbers: confirm first, compute after "haan"


async def test_resumed_call_uses_reconnect_line(call_env):
    s = new_session(call_env, resumed=True)
    text = await s.start(resumed=True)
    assert text and not [e for e in call_env.store.events("u1") if e.kind == "call_started"]


async def test_filler_speaks_the_callers_language_even_on_their_first_utterance(make_env):
    """Regression: the language snapshot was taken before run_turn updated it, so the first 'one moment' was English."""
    from sara import templates as T
    env = make_env(emi_handler(), json_handler=json_router())
    s = new_session(env)
    await s.on_user_utterance("paanch lakh ka loan chahiye, barah percent, teen saal ke liye")
    spoken = Spoken()
    await s.respond(spoken)
    assert spoken.lines, "a calc filler should have been spoken"
    assert spoken.lines[0] == s._speakable(T.line("filler_calc", "hinglish", "latin"))


# ---- found by the browser test: Sara checked in every 7 s forever and never hung up ----
def test_idle_check_in_then_hang_up_even_when_the_check_in_is_spoken_through_the_bot_started_path():
    from sara.voice.core import IdleMonitor
    t = [0.0]
    m = IdleMonitor(7.0, 10.0, lambda: t[0])
    m.bot_done()
    t[0] = 7.1
    assert m.tick() == "checkin" and m.level == 1
    m.pause()                                         # the check-in line starts playing (BotStartedSpeaking)
    assert m.level == 1                               # the level survives; activity() would have reset it to 0
    m.bot_done(keep_level=True)                       # ... and finishes
    t[0] = 17.5
    assert m.tick() == "hangup"


def test_the_callers_voice_does_reset_the_idle_level():
    from sara.voice.core import IdleMonitor
    t = [0.0]
    m = IdleMonitor(7.0, 10.0, lambda: t[0])
    m.bot_done(); t[0] = 7.1
    assert m.tick() == "checkin"
    m.activity()
    assert m.level == 0 and m.armed_at is None


def test_the_caller_talking_resets_the_idle_clock_and_counts_silence_from_when_they_stop():
    from sara.voice.core import IdleMonitor
    t = [0.0]
    m = IdleMonitor(10.0, 15.0, lambda: t[0])
    m.bot_done()
    t[0] = 9.0
    m.user_speaking()                                  # they start a long sentence at 9 s
    t[0] = 40.0
    assert m.tick() is None                            # still talking at 40 s: no "hello?" over them
    m.user_quiet()
    t[0] = 49.0
    assert m.tick() is None                            # 9 s of silence since THEY stopped
    t[0] = 50.1
    assert m.tick() == "checkin"
