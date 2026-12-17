"""What the brain does when the model misbehaves: truncation, broken streams, empty replies, bad tool calls,
and a user talking over Sara. Chat and voice."""
from __future__ import annotations

import asyncio
import json

import pytest

from sara.llm import LLMUnavailable
from sara.resilient import ResilientLLM

from .faulty import FakeLLM, HttpErr, emi_args
from .test_brain import user_event


@pytest.fixture
def env(make_env):
    return make_env(lambda c: "unused", json_handler=lambda s, u: {})


def use(env, plans, **kw):
    llm = FakeLLM(plans)
    env.llm = env.brain.llm = llm
    return llm


async def chat(env, text="Namaste Sara"):
    return await env.brain.run_turn("u1", "chat", [user_event(env, text)])


async def voice(env, text="Namaste Sara", on_event=None):
    said: list[str] = []

    async def on_sentence(t):
        said.append(t)
    r = await env.brain.run_turn("u1", "voice", [user_event(env, text, "voice")], on_sentence=on_sentence, on_event=on_event)
    return r, said


# ============================================================================================ chat: max_tokens
async def test_chat_truncated_reply_is_regenerated_with_more_headroom(env):
    llm = use(env, [{"parts": ["Haan ji, bataiye. Aapka busin"], "stop": "max_tokens"}, {"parts": ["Haan ji, bataiye."]}])
    r = await chat(env)
    assert r.text == "Haan ji, bataiye." and r.regenerated == 1 and "truncated" in r.faults and not r.degraded
    assert llm.calls[1]["max_tokens"] == 2 * llm.calls[0]["max_tokens"]
    assert "cut off" in llm.calls[1]["final_system"]                     # the model is told why it is being asked again


async def test_chat_truncated_twice_keeps_only_complete_sentences(env):
    use(env, [{"parts": ["Haan ji, bataiye. Aapka busin"], "stop": "max_tokens"}])
    r = await chat(env)
    assert r.text == "Haan ji, bataiye." and not r.violations and "truncated" in r.faults


async def test_chat_truncated_with_no_complete_sentence_says_the_honest_fallback(env):
    use(env, [{"parts": ["Aapka busin"], "stop": "max_tokens"}])
    r = await chat(env)
    assert r.degraded and r.fallback and "Aapka busin" not in r.text and r.text


async def test_truncated_tool_call_is_not_executed(env):
    llm = use(env, [{"parts": [("tool", "calc_emi", emi_args())], "stop": "max_tokens"}, {"parts": ["Kitna loan chahiye?"]}])
    r = await chat(env, "5 lakh 12% 3 saal EMI?")
    assert r.tool_calls == [] and r.text == "Kitna loan chahiye?"


# ============================================================================================ chat: broken stream
async def test_chat_stream_that_breaks_is_retried_once_cleanly(env):
    use(env, [{"parts": ["Haan ji, ", "bata"], "die_after": 1, "exc": ConnectionError("reset")}, {"parts": ["Haan ji, bataiye."]}])
    from sara.resilient import ResilientLLM
    env.brain.llm = ResilientLLM([env.llm], env.settings)                # StreamBroken comes from the wrapper
    r = await chat(env)
    assert r.text == "Haan ji, bataiye." and "stream_broken" in r.faults and not r.degraded


async def test_chat_stream_that_keeps_breaking_ends_on_an_honest_line_not_a_crash(env):
    use(env, [{"parts": ["Haan ji, ", "bata"], "die_after": 1, "exc": ConnectionError("reset")}])
    env.brain.llm = ResilientLLM([env.llm], env.settings)
    r = await chat(env)
    assert r.degraded and r.fallback and r.text and "bata" not in r.text


async def test_model_unreachable_propagates_so_the_actor_can_say_sorry(env):
    use(env, [{"raise_first": HttpErr(503)}])
    env.brain.llm = ResilientLLM([env.llm], env.settings.with_(llm_backoff_s=0.001))
    with pytest.raises(LLMUnavailable):
        await chat(env)


async def test_actor_turns_an_unreachable_model_into_a_reply_and_a_trace(env):
    use(env, [{"raise_first": HttpErr(503)}])
    env.brain.llm = ResilientLLM([env.llm], env.settings.with_(llm_backoff_s=0.001))
    actor = env.actor()
    await actor.submit("Namaste", "chat")
    await asyncio.sleep(0.6)
    sara = [e for e in env.store.events("u1") if e.role == "sara"]
    assert len(sara) == 1 and sara[0].text.startswith("Sorry")
    tr = env.store.traces("chat")[-1]["data"]
    assert tr["degraded"] and "llm_unavailable" in tr["faults"]


# ============================================================================================ voice
async def test_voice_never_speaks_a_cut_off_sentence(env):
    use(env, [{"parts": ["Haan ji. Aapka busin"], "stop": "max_tokens"}])
    r, said = await voice(env)
    assert said == ["Haan ji."] and "truncated" in r.faults and not r.degraded


async def test_voice_budget_eaten_by_thinking_retries_with_headroom(env):
    llm = use(env, [{"parts": [], "stop": "max_tokens"}, {"parts": ["Haan ji, boliye. "]}])
    r, said = await voice(env)
    assert said == ["Haan ji, boliye."] and llm.calls[1]["max_tokens"] == 2 * llm.calls[0]["max_tokens"]


async def test_voice_empty_reply_is_never_silence(env):
    use(env, [{"parts": []}])
    r, said = await voice(env)
    assert len(said) == 1 and r.degraded and "empty" in r.faults


async def test_voice_break_before_any_sentence_is_retried_silently(env):
    use(env, [{"parts": ["Haan"], "die_after": 1, "exc": ConnectionError("x")}, {"parts": ["Haan ji, boliye. "]}])
    env.brain.llm = ResilientLLM([env.llm], env.settings)
    r, said = await voice(env)
    assert said == ["Haan ji, boliye."] and "stream_broken" in r.faults and not r.degraded


async def test_voice_break_after_speaking_keeps_it_and_adds_a_recovery_line(env):
    use(env, [{"parts": ["Haan ji, bataiye. ", "Aapka loan"], "die_after": 2, "exc": ConnectionError("x")}])
    env.brain.llm = ResilientLLM([env.llm], env.settings)
    r, said = await voice(env)
    assert said[0] == "Haan ji, bataiye." and len(said) == 2 and "line" in said[1].lower() and r.degraded
    assert env.llm.started == 1                                           # nothing was re-asked: that would repeat what the caller heard


async def test_voice_passes_its_role_so_the_wrapper_can_hedge(env):
    llm = use(env, [{"parts": ["Haan ji. "]}])
    await voice(env)
    assert llm.calls[0]["role"] == "voice"
    await chat(env, "ek aur baat")
    assert llm.calls[-1]["role"] == "chat"


async def test_hedged_voice_turn_is_recorded_in_the_trace(env):
    use(env, [{"delay_first": 2.0, "parts": ["slow"]}, {"parts": ["Haan ji, boliye. "]}])
    env.brain.llm = ResilientLLM([env.llm], env.settings.with_(llm_hedge_after_s=0.05, llm_first_event_s_voice=1.0))
    r, said = await voice(env)
    assert said == ["Haan ji, boliye."] and "hedge" in r.faults and r.trace["llm_rounds"][0]["hedged"]


# ============================================================================================ tools
async def test_unknown_tool_gets_a_corrective_result_and_the_turn_continues(env):
    llm = use(env, [{"parts": [("tool", "web_search", {"q": "x"})]}, {"parts": ["Seedha bata deti hoon."]}])
    r = await chat(env, "interest rate kya hai?")
    res = json.loads(llm.calls[1]["messages"][-1]["content"][0]["content"])
    assert "no tool called 'web_search'" in res["error"] and "calc_emi" in res["error"]
    assert r.text == "Seedha bata deti hoon." and "unknown_tool" in r.faults


async def test_calc_emi_with_missing_arguments_says_exactly_what_is_missing(env):
    llm = use(env, [{"parts": [("tool", "calc_emi", {"principal": 500000})]}, {"parts": ["Rate aur saal batao."]}])
    r = await chat(env, "5 lakh ka loan chahiye")
    res = json.loads(llm.calls[1]["messages"][-1]["content"][0]["content"])
    assert "rate_percent" in res["error"] and "tenure_unit" in res["error"] and "tool_error" in r.faults


async def test_calc_emi_crash_is_contained_and_tells_the_model_not_to_state_a_figure(env, monkeypatch):
    monkeypatch.setattr(env.brain, "_tool_calc_emi", lambda *a, **k: 1 / 0)
    llm = use(env, [{"parts": [("tool", "calc_emi", emi_args())]}, {"parts": ["Abhi hisaab nahi ho paya, phir se batao."]}])
    r = await chat(env, "5 lakh 12% 3 saal EMI?")
    res = json.loads(llm.calls[1]["messages"][-1]["content"][0]["content"])
    assert "Do not state any EMI figure" in res["error"] and "tool_crash" in r.faults and "₹" not in r.text


async def test_tool_loop_that_never_ends_still_produces_a_reply(env):
    use(env, [{"parts": [("tool", "web_search", {})]}, {"parts": [("tool", "web_search", {})]}, {"parts": [("tool", "web_search", {})]},
              {"parts": [("tool", "web_search", {})]}, {"parts": ["Theek hai."]}])
    r = await chat(env)
    assert r.text                                                         # empty is caught by the guard and regenerated / repaired


# ============================================================================================ barge-in reaches the model
async def test_cancelling_a_voice_turn_closes_the_model_request(env):
    use(env, [{"parts": ["Pehla vakya. ", "Doosra"], "part_delay": 0.02, "hang_after_parts": True}])
    env.brain.llm = ResilientLLM([env.llm], env.settings.with_(llm_stall_s_voice=10.0))
    spoken = asyncio.Event()

    async def on_sentence(t):
        spoken.set()
    ev = user_event(env, "namaste", "voice")
    task = asyncio.create_task(env.brain.run_turn("u1", "voice", [ev], on_sentence=on_sentence))
    await asyncio.wait_for(spoken.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0.05)
    assert env.llm.closed == env.llm.started == 1                         # the model call stopped with the audio


# ---- a stray-script word from the model must not reach the user or the speaker ----
async def test_voice_drops_a_sentence_with_a_stray_script_and_keeps_the_rest(env):
    use(env, [{"parts": ["Aapki beti ki shaadi March mein hai. ", "તૈયારી कैसी चल रही है? ", "Batao."]}])
    r, said = await voice(env)
    assert said[0] == "Aapki beti ki shaadi March mein hai." and not any("તૈ" in s for s in said) and "foreign_script_dropped" in r.faults


async def test_chat_regenerates_then_strips_a_stray_script(env):
    use(env, [{"parts": ["Beti ki shaadi March mein hai. તૈયારી kaisi chal rahi hai?"]}])
    r = await chat(env, "meri beti ki shaadi kab hai?")
    assert "તૈ" not in r.text and "March" in r.text and r.regenerated == 1
