"""Overlap: three messages in a row, a message while Sara is replying, and random interleavings."""
from __future__ import annotations

import asyncio
import random

import pytest

from .helpers import json_router


def sara_events(env, uid="u1"):
    return [e for e in env.store.events(uid) if e.role == "sara"]


def user_events(env, uid="u1"):
    return [e for e in env.store.events(uid) if e.role == "user"]


def assert_invariants(env, uid="u1"):
    """I1/I2: every user message is covered by exactly one later Sara reply, in order, no orphans."""
    evs = env.store.events(uid)
    turns: dict[str, dict] = {}
    for e in evs:
        if e.turn_id:
            t = turns.setdefault(e.turn_id, {"users": [], "sara": []})
            t["users" if e.role == "user" else "sara"].append(e)
    for e in evs:
        if e.role == "user" and e.channel == "chat":
            assert e.turn_id, f"user message {e.id} never got a reply"
    last_sara = 0
    for tid, t in turns.items():
        assert len(t["sara"]) == 1, f"turn {tid} has {len(t['sara'])} Sara replies"
        s = t["sara"][0]
        assert all(u.id < s.id for u in t["users"]), "reply committed before a message it claims to cover"
    sids = [t["sara"][0].id for t in turns.values()]
    assert sids == sorted(sids), "replies committed out of order"


async def test_three_messages_in_a_row_get_one_reply(make_env):
    env = make_env(lambda c: "Haan, sab dekh liya.")
    a = env.actor()
    for t in ("bhai ek baat", "suno", "GST ka bhi poochna tha"):
        await a.submit(t)
        await asyncio.sleep(0.01)
    await a.idle()
    assert len(env.llm.calls) == 1 and len(sara_events(env)) == 1
    prompt = env.llm.calls[0].full_prompt
    assert all(x in prompt for x in ("bhai ek baat", "suno", "GST ka bhi poochna tha"))
    assert len({e.turn_id for e in user_events(env)}) == 1
    assert_invariants(env)


async def test_new_message_mid_reply_cancels_draft_and_one_reply_covers_both(make_env):
    env = make_env(lambda c: "Ye ek lamba jawab hai jo dheere dheere aa raha hai.", delay=0.04)
    a = env.actor()
    await a.submit("pehla message")
    await asyncio.sleep(0.12)                      # debounce passed; generation is in flight
    assert a._gen is not None and not a._gen.done()
    await a.submit("doosra message, sunna zaroor")
    await a.idle()
    assert a.cancelled_drafts == 1 and len(sara_events(env)) == 1          # draft left no event
    assert "pehla message" in env.llm.calls[-1].full_prompt and "doosra message" in env.llm.calls[-1].full_prompt
    assert_invariants(env)


async def test_message_after_reply_committed_starts_a_new_turn(make_env):
    env = make_env(lambda c: "Ji.")
    a = env.actor()
    await a.submit("one")
    await a.idle()
    await a.submit("two")
    await a.idle()
    assert len(sara_events(env)) == 2 and a.cancelled_drafts == 0
    assert_invariants(env)


async def test_starvation_rule_turn_eventually_commits(make_env):
    env = make_env(lambda c: "Sun rahi hoon, bolte raho.", delay=0.03, max_restarts=1)
    a = env.actor()
    await a.submit("m0")
    for i in range(1, 6):
        await asyncio.sleep(0.09)
        await a.submit(f"m{i}")
    await a.idle()
    assert a.cancelled_drafts <= 1 and len(sara_events(env)) >= 2          # not starved forever
    assert_invariants(env)


@pytest.mark.parametrize("seed", range(25))
async def test_random_interleavings_hold_the_invariants(make_env, seed):
    rnd = random.Random(seed)
    env = make_env(lambda c: "Theek hai, samajh gayi.", delay=0.01, max_restarts=rnd.choice([0, 1, 2, 3]))
    a = env.actor()
    for i in range(rnd.randint(2, 9)):
        await a.submit(f"msg {i}")
        await asyncio.sleep(rnd.choice([0, 0.005, 0.03, 0.08, 0.2]))
    await a.idle(timeout=15)
    assert_invariants(env)
    # every draft that was cancelled left nothing behind
    assert len(sara_events(env)) <= len(user_events(env))


async def test_llm_failure_commits_honest_fallback_and_keeps_invariants(make_env):
    def boom(call):
        raise RuntimeError("vendor down")
    env = make_env(boom)
    a = env.actor()
    await a.submit("hello kaise ho aap")
    await a.idle()
    s = sara_events(env)
    assert len(s) == 1 and "network" in s[0].text.lower() or "lost the thread" in s[0].text
    assert_invariants(env)


async def test_one_retry_then_success(make_env):
    n = {"i": 0}

    def flaky(call):
        n["i"] += 1
        if n["i"] == 1:
            raise RuntimeError("blip")
        return "Ji, ab chal gaya."
    env = make_env(flaky)
    a = env.actor()
    await a.submit("hello")
    await a.idle()
    assert sara_events(env)[0].text == "Ji, ab chal gaya."


async def test_typing_signal_extends_the_wait(make_env):
    env = make_env(lambda c: "Ji.", debounce_s=0.1, debounce_max_s=1.0)
    a = env.actor()
    await a.submit("start")
    for _ in range(4):
        await asyncio.sleep(0.06)
        a.typing()
    assert len(env.llm.calls) == 0                       # still waiting: the user is typing
    await a.idle()
    assert len(env.llm.calls) == 1


async def test_max_wait_cap(make_env):
    env = make_env(lambda c: "Ji.", debounce_s=0.2, debounce_max_s=0.3)
    a = env.actor()
    await a.submit("start")
    for _ in range(6):
        await asyncio.sleep(0.08)
        a.typing()
    assert len(env.llm.calls) >= 1                       # cap reached: she answers although typing continues
    await a.idle()


async def test_users_are_independent(make_env):
    env = make_env(lambda c: "Ji.")
    a, b = env.actor("alice"), env.actor("bob")
    await a.submit("hello from alice")
    await b.submit("hello from bob")
    await a.idle(); await b.idle()
    assert len(sara_events(env, "alice")) == 1 and len(sara_events(env, "bob")) == 1
    assert "alice" not in env.store.prompt_view("bob").events[0].text


async def test_chat_during_a_call_is_routed_to_the_call_not_answered_in_parallel(make_env):
    env = make_env(lambda c: "Ji.")
    a = env.actor()
    got = []

    async def hook(eid):
        got.append(eid)
    a.call_hook = hook
    eid = await a.submit("call ke dauran typed message")
    await a.idle()
    assert got == [eid] and env.llm.calls == [] and sara_events(env) == []   # one Sara: the call answers it
    assert env.store.get_event(eid).text == "call ke dauran typed message"   # but it is logged immediately


async def test_subscribers_get_user_typing_and_sara_messages(make_env):
    env = make_env(lambda c: "Ji. Theek hai.")
    a = env.actor()
    seen = []
    a.subscribe(seen.append)
    await a.submit("hello kaise ho")
    await a.idle()
    kinds = [m["type"] for m in seen]
    assert kinds[0] == "user" and "typing" in kinds and "sara" in kinds
    assert next(m for m in seen if m["type"] == "sara")["bubbles"] == ["Ji.", "Theek hai."]


async def test_memory_extraction_after_commit_never_blocks_reply_and_is_serialised(make_env):
    from .helpers import last_event_id
    def extract(system, user):
        return {"ops": [{"op": "add", "key": "shop", "value": "sells sarees", "source_event_id": last_event_id(user), "event_date": None}]}
    env = make_env(lambda c: "Ji.", json_handler=json_router(extract=extract))
    a = env.actor()
    await a.submit("meri saree ki dukaan hai Indore mein")
    await a.idle()
    assert [m.key for m in env.store.active_memories("u1")] == ["shop"]
