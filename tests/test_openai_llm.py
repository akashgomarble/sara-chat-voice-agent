"""The OpenAI adapter against a fake client: message translation both ways, tool-call assembly from deltas,
stop-reason mapping, usage/cost accounting, the spend guard, and the whole brain loop through it."""
from __future__ import annotations

import json
from types import SimpleNamespace as NS

import pytest

from sara import prompt as P
from sara.config import Settings
from sara.llm import LLMEvent, resolve_mode
from sara.openai_llm import SPEND, BudgetExhausted, OpenAILLM, cost_usd, reset_spend, to_openai_messages, to_openai_tools
from sara.resilient import ResilientLLM

from .faulty import HttpErr
from .test_brain import user_event

S = Settings(db_path=":memory:", llm="openai", resilient=False)


@pytest.fixture(autouse=True)
def _fresh_spend():
    reset_spend()
    yield
    reset_spend()


# ---------------------------------------------------------------------------------------------- fake client
def chunk(text=None, tool=None, finish=None, usage=None):
    delta = NS(content=text, tool_calls=[tool] if tool else None)
    return NS(choices=[NS(delta=delta, finish_reason=finish)] if (text is not None or tool or finish) else [], usage=usage)


def tc(index, id=None, name=None, args=None):
    return NS(index=index, id=id, function=NS(name=name, arguments=args))


def usage(pin=100, pout=20, cached=0):
    return NS(prompt_tokens=pin, completion_tokens=pout, prompt_tokens_details=NS(cached_tokens=cached))


class FakeStream:
    def __init__(self, chunks, boom=None):
        self.chunks, self.boom, self.closed = chunks, boom, False

    def __aiter__(self):
        return self._gen()

    async def _gen(self):
        for i, c in enumerate(self.chunks):
            if self.boom is not None and i == self.boom[0]:
                raise self.boom[1]
            yield c

    async def close(self):
        self.closed = True


class FakeClient:
    def __init__(self, *streams):
        self.streams, self.params, self.chat = list(streams), [], None
        self.chat = NS(completions=NS(create=self._create))

    async def _create(self, **params):
        self.params.append(params)
        if not self.streams:
            raise AssertionError("unexpected extra call")
        s = self.streams.pop(0)
        if isinstance(s, Exception):
            raise s
        return s


async def collect(llm, **over):
    kw = dict(system=["persona", "memory"], messages=[{"role": "user", "content": "hi"}], tools=[], max_tokens=50)
    kw.update(over)
    return [e async for e in llm.stream(**kw)]


# ---------------------------------------------------------------------------------------------- translation
def test_history_translates_text_tool_calls_and_tool_results():
    sdk_text = NS(type="text", text="Ek second.")
    sdk_tool = NS(type="tool_use", id="toolu_1", name="calc_emi", input={"principal": 500000})
    sdk_thinking = NS(type="thinking", thinking="")
    msgs = [
        {"role": "user", "content": "loan?"},
        {"role": "assistant", "content": [sdk_thinking, sdk_text, sdk_tool]},                       # Anthropic SDK objects
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": '{"emi": 16607}', "is_error": False}]},
        {"role": "assistant", "content": [{"type": "text", "text": "EMI ₹16,607."}]},               # our own dict blocks
        {"role": "user", "content": "thanks"},
    ]
    out = to_openai_messages(["persona", "memory"], msgs, "REPLY LANGUAGE: Hinglish")
    assert [m["role"] for m in out] == ["system", "system", "user", "assistant", "tool", "assistant", "user", "system"]
    asst = out[3]
    assert asst["content"] == "Ek second." and asst["tool_calls"][0]["id"] == "toolu_1"
    assert json.loads(asst["tool_calls"][0]["function"]["arguments"]) == {"principal": 500000}
    assert out[4] == {"role": "tool", "tool_call_id": "toolu_1", "content": '{"emi": 16607}'}
    assert out[-1] == {"role": "system", "content": "REPLY LANGUAGE: Hinglish"}                  # the per-turn note stays LAST (cache prefix intact)
    assert out[0]["content"] == "persona"                                                         # stable prefix first


def test_tool_only_assistant_message_has_null_content():
    out = to_openai_messages([], [{"role": "assistant", "content": [{"type": "tool_use", "id": "a", "name": "calc_emi", "input": {}}]}], None)
    assert out == [{"role": "assistant", "content": None, "tool_calls": [{"id": "a", "type": "function", "function": {"name": "calc_emi", "arguments": "{}"}}]}]


def test_tool_schema_translates():
    t = to_openai_tools([P.CALC_EMI_TOOL])[0]
    assert t["type"] == "function" and t["function"]["name"] == "calc_emi" and t["function"]["parameters"] == P.CALC_EMI_TOOL["input_schema"]


# ---------------------------------------------------------------------------------------------- streaming
async def test_text_stream_usage_cache_and_request_shape():
    st = FakeStream([chunk("Haan "), chunk("ji."), chunk(finish="stop"), chunk(usage=usage(2000, 10, cached=1792))])
    c = FakeClient(st)
    evs = await collect(OpenAILLM(S, client=c), final_system="note")
    assert "".join(e.text for e in evs if e.kind == "text") == "Haan ji."
    done = evs[-1]
    assert done.kind == "done" and done.stop_reason == "end_turn" and done.usage["cache_read"] == 1792
    assert done.assistant_content == [{"type": "text", "text": "Haan ji."}]
    p = c.params[0]
    assert p["model"] == "gpt-6-luna" and p["stream"] and p["stream_options"] == {"include_usage": True}
    assert p["max_completion_tokens"] == 50 and "max_tokens" not in p and "temperature" not in p and "top_p" not in p
    assert p["reasoning_effort"] == "none" and "tools" not in p
    assert st.closed                                                                              # the request is closed at the end


async def test_effort_can_be_omitted_for_non_reasoning_models():
    c = FakeClient(FakeStream([chunk("ok", finish="stop")]))
    await collect(OpenAILLM(S.with_(openai_effort=""), client=c))
    assert "reasoning_effort" not in c.params[0]


async def test_tool_call_deltas_are_assembled_by_index():
    st = FakeStream([chunk(tool=tc(0, id="call_1", name="calc_emi", args="")),
                     chunk(tool=tc(0, args='{"principal": 5000')), chunk(tool=tc(0, args='00, "rate_percent": 12}')),
                     chunk(finish="tool_calls"), chunk(usage=usage())])
    evs = await collect(OpenAILLM(S, client=FakeClient(st)), tools=[P.CALC_EMI_TOOL])
    tools = [e.tool for e in evs if e.kind == "tool_use"]
    assert [(t.id, t.name, t.input) for t in tools] == [("call_1", "calc_emi", {"principal": 500000, "rate_percent": 12})]
    done = evs[-1]
    assert done.stop_reason == "tool_use"
    assert done.assistant_content == [{"type": "tool_use", "id": "call_1", "name": "calc_emi", "input": {"principal": 500000, "rate_percent": 12}}]


async def test_two_parallel_tool_calls_keep_their_own_arguments():
    st = FakeStream([chunk(tool=tc(0, id="a", name="calc_emi", args='{"x":1}')), chunk(tool=tc(1, id="b", name="calc_emi", args='{"x":2}')),
                     chunk(finish="tool_calls"), chunk(usage=usage())])
    evs = await collect(OpenAILLM(S, client=FakeClient(st)), tools=[P.CALC_EMI_TOOL])
    assert [(e.tool.id, e.tool.input) for e in evs if e.kind == "tool_use"] == [("a", {"x": 1}), ("b", {"x": 2})]


async def test_garbled_tool_arguments_become_an_empty_input_not_a_crash():
    st = FakeStream([chunk(tool=tc(0, id="a", name="calc_emi", args='{"principal": 50')), chunk(finish="length"), chunk(usage=usage())])
    evs = await collect(OpenAILLM(S, client=FakeClient(st)), tools=[P.CALC_EMI_TOOL])
    assert [e.tool.input for e in evs if e.kind == "tool_use"] == [{}]


@pytest.mark.parametrize("finish,expected", [("stop", "end_turn"), ("length", "max_tokens"), ("content_filter", "refusal")])
async def test_stop_reasons_map_to_the_brains_vocabulary(finish, expected):
    evs = await collect(OpenAILLM(S, client=FakeClient(FakeStream([chunk("x", finish=finish), chunk(usage=usage())]))))
    assert evs[-1].stop_reason == expected


async def test_a_dead_stream_raises_for_the_wrapper_to_classify_and_still_closes():
    st = FakeStream([chunk("Haan "), chunk("ji")], boom=(1, ConnectionError("reset")))
    llm = OpenAILLM(S, client=FakeClient(st))
    got = []
    with pytest.raises(ConnectionError):
        async for e in llm.stream(system=["p"], messages=[{"role": "user", "content": "hi"}], tools=[], max_tokens=20):
            got.append(e)
    assert "".join(e.text for e in got) == "Haan " and st.closed


async def test_closing_the_consumer_closes_the_openai_request_barge_in():
    st = FakeStream([chunk("One. "), chunk("Two. "), chunk("Three.")])
    agen = OpenAILLM(S, client=FakeClient(st)).stream(system=["p"], messages=[{"role": "user", "content": "hi"}], tools=[], max_tokens=20)
    await agen.__anext__()
    await agen.aclose()
    assert st.closed


# ---------------------------------------------------------------------------------------------- spend guard
def test_cost_uses_documented_prices_and_a_stated_assumption_for_unknown_models():
    assert cost_usd("gpt-6-luna", 1_000_000, 1_000_000) == pytest.approx(0.60)
    assert cost_usd("some-new-model", 1_000_000, 1_000_000) == pytest.approx(6.0)               # assumed $1 / $5, not the priciest model


async def test_calls_can_use_a_faster_model_than_chat():
    c = FakeClient(FakeStream([chunk("a", finish="stop"), chunk(usage=usage())]), FakeStream([chunk("b", finish="stop"), chunk(usage=usage())]))
    llm = OpenAILLM(S.with_(openai_voice_model="gpt-4.1-mini"), client=c)
    await collect(llm, role="voice")
    await collect(llm, role="chat")
    assert [p["model"] for p in c.params] == ["gpt-4.1-mini", "gpt-6-luna"]


async def test_spend_is_tracked_and_the_guard_stops_calls():
    llm = OpenAILLM(S.with_(openai_budget_usd=0.0004), client=FakeClient(
        FakeStream([chunk("ok", finish="stop"), chunk(usage=usage(4000, 100))]), FakeStream([chunk("never", finish="stop")])))
    await collect(llm)
    assert SPEND.calls == 1 and SPEND.usd == pytest.approx(0.00045)                                # 4000 in x $0.10 + 100 out x $0.50 per 1M
    with pytest.raises(BudgetExhausted):
        await collect(llm)                                                                         # the second request is never sent
    assert llm.client.streams                                                                      # (the unused stream is still queued)


# ---------------------------------------------------------------------------------------------- json + selection
async def test_complete_json_parses_fenced_output():
    r = NS(choices=[NS(message=NS(content='```json\n{"ops": []}\n```'))], usage=usage())
    c = FakeClient(r)
    assert await OpenAILLM(S, client=c).complete_json(system="s", user="u") == {"ops": []}
    assert c.params[0]["max_completion_tokens"] == 500


def test_auto_prefers_anthropic_then_openai_then_offline(monkeypatch, tmp_path):
    from sara import llm as L
    s = S.with_(llm="auto")
    monkeypatch.setattr(L, "have_credentials", lambda: False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert resolve_mode(s) == "offline"
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    assert resolve_mode(s) == "openai"
    monkeypatch.setattr(L, "have_credentials", lambda: True)
    assert resolve_mode(s) == "anthropic"


# ---------------------------------------------------------------------------------------------- the real brain through it
@pytest.fixture
def env(make_env):
    return make_env(lambda c: "unused", json_handler=lambda s, u: {})


async def test_brain_computes_emi_through_the_openai_adapter(env):
    """Tool call -> brain runs calc_emi -> result goes back in OpenAI shape -> reply states the exact figure."""
    st1 = FakeStream([chunk(tool=tc(0, id="call_9", name="calc_emi", args=json.dumps(
        dict(principal=500000, rate_percent=12, rate_period="per_year", rate_basis="reducing", tenure_value=3, tenure_unit="years")))),
        chunk(finish="tool_calls"), chunk(usage=usage())])
    st2 = FakeStream([chunk("Aapki EMI ₹16,607 hogi."), chunk(finish="stop"), chunk(usage=usage())])
    client = FakeClient(st1, st2)
    env.llm = env.brain.llm = OpenAILLM(S, client=client)
    r = await env.brain.run_turn("u1", "chat", [user_event(env, "Mujhe 5 lakh ka loan chahiye 12% pe 3 saal ke liye, EMI kitni hogi?")])
    assert "₹16,607" in r.text and r.emi == 16607 and not r.fallback
    second = client.params[1]["messages"]
    assert second[-1]["role"] == "system" or second[-2]["role"] == "tool"
    tool_msgs = [m for m in second if m["role"] == "tool"]
    assert tool_msgs and tool_msgs[0]["tool_call_id"] == "call_9" and json.loads(tool_msgs[0]["content"])["emi"] == 16607
    assert any(m["role"] == "assistant" and m.get("tool_calls") for m in second)


async def test_hedging_works_across_a_provider_boundary(env):
    """Primary hangs, the hedge goes to a different backend: the brain cannot tell, and the history stays valid."""
    from .faulty import FakeLLM
    slow = FakeLLM([{"delay_first": 2.0, "parts": ["slow"]}], "anthropic-ish")
    fast = OpenAILLM(S, client=FakeClient(FakeStream([chunk("Haan ji, boliye. "), chunk(finish="stop"), chunk(usage=usage())])))
    env.brain.llm = ResilientLLM([slow, fast], env.settings.with_(llm_hedge_after_s=0.05, llm_first_event_s_voice=1.0))
    said = []

    async def on_sentence(t):
        said.append(t)
    r = await env.brain.run_turn("u1", "voice", [user_event(env, "Namaste", "voice")], on_sentence=on_sentence)
    assert said == ["Haan ji, boliye."] and "hedge" in r.faults and "fallback_model" in r.faults and slow.closed == slow.started


async def test_rate_limit_from_the_sdk_is_retried_by_the_wrapper(env):
    ok = FakeStream([chunk("Theek hai."), chunk(finish="stop"), chunk(usage=usage())])
    llm = OpenAILLM(S, client=FakeClient(HttpErr(429), ok))
    env.brain.llm = ResilientLLM([llm], env.settings.with_(llm_backoff_s=0.001))
    r = await env.brain.run_turn("u1", "chat", [user_event(env, "Namaste Sara")])
    assert r.text == "Theek hai." and "retry" in r.faults
