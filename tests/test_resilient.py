"""ResilientLLM: deadlines, hedging, retry, failover, and the commit-point rule."""
from __future__ import annotations

import asyncio

import pytest

from sara.config import Settings
from sara.llm import LLMUnavailable, StreamBroken
from sara.resilient import ResilientLLM, classify

from .faulty import FakeLLM, HttpErr

S = Settings(db_path=":memory:", llm="scripted", llm_attempts=2, llm_hedge_after_s_chat=0.0, llm_first_event_s_chat=0.4, llm_first_event_s_voice=0.4,
             llm_hedge_after_s=0.05, llm_stall_s_chat=0.15, llm_stall_s_voice=0.15, llm_backoff_s=0.001, llm_json_timeout_s=0.2)
REQ = dict(system=["s"], messages=[{"role": "user", "content": "hi"}], tools=[], max_tokens=50)
OK = {"parts": ["Hello there. ", "Bye."]}


async def collect(llm, role="chat"):
    return [e async for e in llm.stream(role=role, **REQ)]


def text(evs):
    return "".join(e.text for e in evs if e.kind == "text")


# ------------------------------------------------------------------------------------ classification
@pytest.mark.parametrize("exc,kind", [
    (HttpErr(429), "retry"), (HttpErr(503), "retry"), (HttpErr(529), "retry"), (HttpErr(408), "retry"),
    (HttpErr(401), "failover"), (HttpErr(403), "failover"),
    (HttpErr(400), "fatal"), (HttpErr(404), "fatal"), (ValueError("bug"), "fatal"), (KeyError("x"), "fatal"),
    (ConnectionError("reset"), "retry"), (asyncio.TimeoutError(), "retry"),
])
def test_classify(exc, kind):
    assert classify(exc) == kind


def test_classify_by_name_for_sdk_errors_without_status():
    class APIConnectionError(Exception): ...
    class OverloadedError(Exception): ...
    assert classify(APIConnectionError()) == "retry" and classify(OverloadedError()) == "retry"


# ------------------------------------------------------------------------------------ before the first event
async def test_happy_path_is_untouched_and_done_carries_meta():
    b = FakeLLM([OK])
    evs = await collect(ResilientLLM([b], S))
    assert text(evs) == "Hello there. Bye."
    meta = evs[-1].meta
    assert evs[-1].kind == "done" and meta["attempts"] == 1 and not meta["hedged"] and meta["faults"] == [] and meta["backend"] == 0
    assert len(b.calls) == 1 and b.calls[0]["role"] == "chat"


async def test_429_then_success_is_invisible_to_the_caller():
    b = FakeLLM([{"raise_first": HttpErr(429)}, OK])
    evs = await collect(ResilientLLM([b], S))
    assert text(evs) == "Hello there. Bye." and len(b.calls) == 2
    assert evs[-1].meta["attempts"] == 2 and any(f.startswith("retry:") for f in evs[-1].meta["faults"])


async def test_a_hung_first_request_on_chat_is_replaced_by_a_hedge_inside_the_deadline():
    b = FakeLLM([{"delay_first": 5, "parts": ["late"]}, OK])
    s = S.with_(llm_first_event_s_chat=1.0, llm_hedge_after_s_chat=0.1)
    evs = await collect(ResilientLLM([b], s))
    assert text(evs) == "Hello there. Bye." and evs[-1].meta["hedged"]
    assert b.closed == b.started                                       # the hung request was cancelled, not abandoned


async def test_auth_failure_fails_over_to_the_second_backend():
    a, b = FakeLLM([{"raise_first": HttpErr(401)}], "primary"), FakeLLM([OK], "backup")
    evs = await collect(ResilientLLM([a, b], S))
    assert text(evs) == "Hello there. Bye." and evs[-1].meta["fallback_used"] and evs[-1].meta["backend_label"] == "backup"
    assert any(f.startswith("failover:") for f in evs[-1].meta["faults"])


async def test_a_bug_style_400_is_not_masked():
    a, b = FakeLLM([{"raise_first": HttpErr(400, "bad param")}]), FakeLLM([OK])
    with pytest.raises(HttpErr):
        await collect(ResilientLLM([a, b], S))
    assert len(b.calls) == 0


async def test_all_attempts_failing_raises_unavailable_with_cause():
    a = FakeLLM([{"raise_first": HttpErr(503)}])
    with pytest.raises(LLMUnavailable) as ei:
        await collect(ResilientLLM([a], S))
    assert len(a.calls) == 2 and "503" in str(ei.value)


async def test_empty_stream_counts_as_a_failure():
    a = FakeLLM([{"parts": [], "stop": "end_turn", "die_after": 0, "exc": ConnectionError("closed")}, OK])
    evs = await collect(ResilientLLM([a], S))
    assert text(evs) == "Hello there. Bye."


# ------------------------------------------------------------------------------------ hedging (voice)
async def test_hedge_fires_when_the_first_attempt_is_slow_and_the_faster_one_wins():
    a = FakeLLM([{"delay_first": 2.0, "parts": ["slow"]}, OK])        # first call hangs, second call is fast
    evs = await collect(ResilientLLM([a], S), role="voice")
    assert text(evs) == "Hello there. Bye." and evs[-1].meta["hedged"] and evs[-1].meta["attempts"] == 2
    assert a.closed == a.started                                       # the loser was cancelled, its request closed


async def test_no_hedge_when_the_first_attempt_answers_in_time():
    a = FakeLLM([{"delay_first": 0.01, "parts": ["Quick. "]}, {"parts": ["never"]}])
    evs = await collect(ResilientLLM([a], S.with_(llm_hedge_after_s=0.3)), role="voice")
    assert text(evs) == "Quick. " and len(a.calls) == 1 and not evs[-1].meta["hedged"]


async def test_hedge_goes_to_the_fallback_model_when_there_is_one():
    p, f = FakeLLM([{"delay_first": 2.0, "parts": ["slow"]}], "primary"), FakeLLM([OK], "fallback")
    evs = await collect(ResilientLLM([p, f], S), role="voice")
    assert text(evs) == "Hello there. Bye." and evs[-1].meta["fallback_used"] and p.closed == p.started


async def test_chat_waits_longer_before_hedging_than_voice():
    a = FakeLLM([{"delay_first": 0.15, "parts": ["Fine. "]}])
    evs = await collect(ResilientLLM([a], S.with_(llm_first_event_s_chat=1.0, llm_hedge_after_s_chat=0.5)), role="chat")
    assert len(a.calls) == 1 and not evs[-1].meta["hedged"]


async def test_voice_first_event_deadline_gives_up_cleanly():
    a = FakeLLM([{"delay_first": 5, "parts": ["x"]}])
    s = S.with_(llm_hedge_after_s=0, llm_first_event_s_voice=0.15)
    with pytest.raises(LLMUnavailable):
        await collect(ResilientLLM([a], s), role="voice")
    assert a.closed == a.started


# ------------------------------------------------------------------------------------ after the first event
async def test_a_stream_that_dies_after_output_is_never_retried_silently():
    a = FakeLLM([{"parts": ["Haan ji. ", "Aapki", "baat"], "die_after": 2, "exc": ConnectionError("reset")}, OK])
    got = []
    with pytest.raises(StreamBroken):
        async for e in ResilientLLM([a], S).stream(role="chat", **REQ):
            got.append(e)
    assert text(got) == "Haan ji. Aapki" and len(a.calls) == 1          # what was delivered stays delivered; no second request


async def test_a_stalled_stream_is_broken_not_awaited_forever():
    a = FakeLLM([{"parts": ["Start. "], "hang_after_parts": True}])
    got = []
    with pytest.raises(StreamBroken):
        async for e in ResilientLLM([a], S).stream(role="chat", **REQ):
            got.append(e)
    assert text(got) == "Start. " and a.closed == 1


async def test_closing_the_consumer_closes_the_model_request_barge_in():
    a = FakeLLM([{"parts": ["One. ", "Two. "], "part_delay": 0.05, "hang_after_parts": True}])
    llm = ResilientLLM([a], S.with_(llm_stall_s_voice=5))
    agen = llm.stream(role="voice", **REQ)
    first = await agen.__anext__()
    assert first.kind == "text"
    await agen.aclose()                                                # what the brain does when a user talks over Sara
    assert a.closed == 1


async def test_cancelling_the_consumer_task_closes_the_model_request():
    a = FakeLLM([{"parts": ["One. "], "hang_after_parts": True}])
    llm = ResilientLLM([a], S.with_(llm_stall_s_voice=5))

    async def consume():
        async for _ in llm.stream(role="voice", **REQ):
            pass
    t = asyncio.create_task(consume())
    await asyncio.sleep(0.05)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t
    await asyncio.sleep(0)
    assert a.closed == 1


# ------------------------------------------------------------------------------------ complete_json
async def test_json_retries_transient_errors():
    a = FakeLLM([{"raise_first": HttpErr(429)}, {"json": {"ops": [1]}}])
    assert await ResilientLLM([a], S).complete_json(system="s", user="u") == {"ops": [1]}


async def test_json_times_out_then_raises_unavailable():
    a = FakeLLM([{"delay_first": 2}])
    with pytest.raises(LLMUnavailable):
        await ResilientLLM([a], S).complete_json(system="s", user="u")


async def test_json_does_not_retry_a_parse_bug():
    a = FakeLLM([{"raise_first": ValueError("no JSON object in model output")}, {"json": {}}])
    with pytest.raises(ValueError):
        await ResilientLLM([a], S).complete_json(system="s", user="u")
    assert a.json_calls == 1


async def test_a_sustained_stall_of_the_primary_is_answered_by_the_backup_every_turn():
    """What a person's call hit: for minutes the primary answered nothing. Every turn must reach the backup inside the call deadline."""
    p, f = FakeLLM([{"delay_first": 30.0, "parts": ["never"]}], "primary"), FakeLLM([OK], "fallback")
    llm = ResilientLLM([p, f], S)
    for _ in range(3):
        evs = await collect(llm, role="voice")
        assert text(evs) == "Hello there. Bye." and evs[-1].meta["fallback_used"]
    assert p.closed == p.started == 3                                  # each hung request was cancelled, none left running


async def test_with_no_backup_a_stall_says_why_it_gave_up():
    p = FakeLLM([{"delay_first": 30.0, "parts": ["never"]}], "primary")
    with pytest.raises(LLMUnavailable) as e:
        await collect(ResilientLLM([p], S), role="voice")
    assert "no first event" in str(e.value) and "hedge" in str(e.value)
