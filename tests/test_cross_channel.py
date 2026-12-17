"""One Sara: what she learns on a call she knows in chat, and the other way round."""
from __future__ import annotations

import re

import pytest

from .helpers import json_router, last_event_id


def add_user(env, text, channel):
    return env.store.get_event(env.store.add_event("u1", channel, "user", text))


async def chat_turn(env, text):
    ev = add_user(env, text, "chat")
    return await env.brain.run_turn("u1", "chat", [ev])


async def voice_turn(env, text):
    ev = add_user(env, text, "voice")
    return await env.brain.run_turn("u1", "voice", [ev], on_sentence=lambda s: _noop())


async def _noop():
    return None


def wedding_extractor(system, user):
    ops = []
    for m in re.finditer(r"\[e(\d+)\] \(([\d-]+), (call|chat)\) ([^\n]*)", user):
        eid, _, _, text = m.groups()
        if "shaadi" in text.lower() and "march" in text.lower():
            ops.append({"op": "update", "key": "daughter_wedding", "value": "daughter's wedding (shaadi) in March", "source_event_id": int(eid), "event_date": "2027-03-10"})
        elif "shaadi" in text.lower():
            ops.append({"op": "add", "key": "daughter_wedding", "value": "daughter's wedding (shaadi) in February", "source_event_id": int(eid), "event_date": "2027-02-10"})
        if "saree" in text.lower():
            ops.append({"op": "add", "key": "shop", "value": "sells sarees", "source_event_id": int(eid), "event_date": None})
    return {"ops": ops}


@pytest.fixture
def env(make_env):
    return make_env(lambda c: "Ji, samajh gayi.", json_handler=json_router(
        extract=wedding_extractor,
        plan=lambda s, u: {"terms": ["shaadi", "wedding", "शादी"], "memory_ids": [], "event_ids": []}))


async def extract(env):
    from sara import memory
    await memory.extract_memories(env.llm, env.store, "u1")


# ---- call -> chat ---------------------------------------------------------------------------------
async def test_said_on_a_call_known_in_chat(env):
    await voice_turn(env, "meri dukaan saree ki hai, Indore mein")
    await extract(env)
    await chat_turn(env, "kal ka sale kaisa raha")
    c = env.llm.calls[-1]
    assert "sells sarees" in c.system[1] and "on a call" in c.system[1]                       # memory
    assert "[on a call" in c.full_prompt and "saree ki hai" in c.full_prompt                  # and the raw utterance


async def test_said_in_chat_known_on_the_call(env):
    await chat_turn(env, "meri beti ki shaadi February mein hai")
    await extract(env)
    await voice_turn(env, "haan ji boliye")
    c = env.llm.calls[-1]
    assert "February" in c.system[1] and "CHANNEL: this is a live phone-style call" in c.final_system


async def test_same_system_prefix_on_both_channels_so_one_prompt_cache(env):
    await chat_turn(env, "hello kaise ho aap")
    await voice_turn(env, "hello kaise ho aap")
    assert env.llm.calls[0].system[0] == env.llm.calls[1].system[0]                           # byte-identical prefix


async def test_language_state_is_shared_across_channels(env):
    await chat_turn(env, "bhai kya haal hai aaj dukaan pe")
    await voice_turn(env, "haan")
    assert "REPLY LANGUAGE: Hinglish" in env.llm.calls[-1].final_system


async def test_voice_replies_enter_the_same_history_as_chat(env):
    env.store.add_event("u1", "voice", "user", "hello", call_id="c1")
    env.store.add_event("u1", "voice", "sara", "Haan ji, boliye.", kind="msg", call_id="c1")
    await chat_turn(env, "ab chat pe hoon")
    assert any(m["role"] == "assistant" and "boliye" in m["content"] for m in env.llm.calls[-1].messages)


async def test_call_summary_is_in_chat_prompt(env):
    env.store.add_event("u1", "system", "system", "User asked about a 5 lakh loan at 12%.", kind="call_summary", call_id="c1")
    await chat_turn(env, "wapas chat pe aa gaya")
    assert "a call just ended. Summary: User asked about a 5 lakh loan" in env.llm.calls[-1].full_prompt


# ---- corrections --------------------------------------------------------------------------------
async def test_correction_replaces_old_value_everywhere(env):
    await chat_turn(env, "meri beti ki shaadi February mein hai")
    await extract(env)
    await voice_turn(env, "sorry shaadi February nahi, March mein hai")
    await extract(env)
    await chat_turn(env, "shaadi ki taiyari ke liye loan chahiye")
    mem_block = env.llm.calls[-1].system[1]
    assert "March" in mem_block and "February" not in mem_block
    assert len(env.store.all_memories("u1")) == 2                 # history kept (superseded), but not rendered


# ---- forget -------------------------------------------------------------------------------------
async def test_forget_removes_a_call_fact_from_the_next_chat_prompt(env):
    await voice_turn(env, "meri beti ki shaadi February mein hai")
    await extract(env)
    assert env.store.active_memories("u1")
    r = await chat_turn(env, "woh shaadi wali baat bhool jao")
    n_before = len(env.llm.calls)
    await chat_turn(env, "ab GST ke baare mein batao")
    assert len(env.llm.calls) > n_before
    for call in env.llm.calls[n_before:]:                      # every prompt built AFTER the forget
        p = call.user_specific.lower()
        assert "shaadi" not in p and "wedding" not in p
    assert not env.store.active_memories("u1")


async def test_forget_in_voice_clears_chat_history_too(env):
    await chat_turn(env, "meri beti ki shaadi February mein hai")
    await extract(env)
    await voice_turn(env, "shaadi wali baat bhool jao")
    n_before = len(env.llm.calls)
    await chat_turn(env, "kya chal raha hai")
    assert len(env.llm.calls) > n_before
    assert all("shaadi" not in c.user_specific.lower() for c in env.llm.calls[n_before:])


async def test_extraction_does_not_resurrect_a_forgotten_fact(env):
    """Race: extraction is queued, forget lands first, extraction must discard the op."""
    await chat_turn(env, "meri beti ki shaadi February mein hai")
    ev_id = env.store.events("u1")[0].id
    from sara import memory
    await memory.forget_flow(env.llm, env.store, "u1", "shaadi bhool jao", [])
    await memory.extract_memories(env.llm, env.store, "u1")
    assert not env.store.active_memories("u1")


async def test_forgotten_text_not_in_any_stored_row(env):
    await chat_turn(env, "meri beti ki shaadi February mein hai")
    await extract(env)
    await chat_turn(env, "shaadi wali baat bhool jao")
    dump = " ".join(e.text for e in env.store.events("u1")) + " ".join(m.value + m.key for m in env.store.all_memories("u1"))
    assert "shaadi" not in dump.lower() and "february" not in dump.lower()


# ---- memory quality ----------------------------------------------------------------------------------
async def test_invalid_extraction_ops_are_ignored(make_env):
    bad = {"ops": [{"op": "add", "key": "Bad Key!", "value": "x", "source_event_id": 1},
                   {"op": "add", "key": "ok_key", "value": "y" * 500, "source_event_id": 1},
                   {"op": "add", "key": "ghost", "value": "from nowhere", "source_event_id": 9999},
                   {"op": "add", "key": "fine", "value": "real fact", "source_event_id": 1, "event_date": "not-a-date"}]}
    env = make_env(lambda c: "Ji.", json_handler=json_router(extract=lambda s, u: bad))
    add_user(env, "my shop sells shoes", "chat")
    from sara import memory
    n = await memory.extract_memories(env.llm, env.store, "u1")
    assert n == 1 and [m.key for m in env.store.active_memories("u1")] == ["fine"]
    assert env.store.active_memories("u1")[0].event_date is None


async def test_extraction_failure_leaves_watermark_for_retry(make_env):
    env = make_env(lambda c: "Ji.", json_handler=lambda s, u: RuntimeError("down"))
    add_user(env, "my shop sells shoes", "chat")
    from sara import memory
    assert await memory.extract_memories(env.llm, env.store, "u1") == 0
    assert env.store.get_state("u1")["extracted_upto"] == 0
