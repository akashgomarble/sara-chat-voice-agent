"""Threads and message ids: identity, context assembly per thread and message, and the rules around them."""
from __future__ import annotations

import asyncio
import sqlite3
import time

import pytest

from sara import memory as M
from sara.store import (MessageNotFound, Store, ThreadAccessDenied, ThreadNotFound, split_message_id)

from .helpers import json_router
from .test_brain import user_event


def chat(st: Store, user, text, tid=None, role="user", **kw):
    return st.get_event(st.add_event(user, "chat", role, text, thread_id=tid, **kw))


# ====================================================================================== ids
def test_message_ids_are_per_thread_sequential_and_stable():
    st = Store()
    a = st.create_thread("u")
    b = st.create_thread("u", make_active=False)
    m = [chat(st, "u", f"a{i}", a.thread_id).message_id for i in range(3)] + [chat(st, "u", "b0", b.thread_id).message_id]
    assert m == [f"{a.thread_id}:1", f"{a.thread_id}:2", f"{a.thread_id}:3", f"{b.thread_id}:1"]      # each thread counts from 1
    assert a.thread_id.startswith("th_") and len(a.thread_id) == 13
    assert st.resolve_message(m[1]).text == "a1" and st.resolve_message(m[3]).text == "b0"


@pytest.mark.parametrize("bad", ["", "7", "th_x", "th_abcdef:0", "th_abcdef:-1", "abc:1", "th_abcdef:x", None])
def test_malformed_message_ids_are_rejected(bad):
    with pytest.raises(ValueError):
        split_message_id(bad)


def test_ids_never_repeat_even_after_archiving_or_redaction():
    st = Store()
    t = st.create_thread("u")
    first = chat(st, "u", "one", t.thread_id)
    chat(st, "u", "two", t.thread_id)
    st.archive_from("u", t.thread_id, first.message_id)
    assert chat(st, "u", "three", t.thread_id).seq == 3                                              # archived rows keep their numbers


def test_a_message_must_belong_to_the_thread_it_is_asked_for_in():
    st = Store()
    a, b = st.create_thread("u"), st.create_thread("u", make_active=False)
    m = chat(st, "u", "hello", a.thread_id)
    with pytest.raises(MessageNotFound):
        st.resolve_message(m.message_id, thread_id=b.thread_id)


# ====================================================================================== which thread
def test_a_user_always_has_an_active_thread_and_events_default_to_it():
    st = Store()
    tid = st.active_thread("u")
    e = chat(st, "u", "hi")
    assert e.thread_id == tid and st.active_thread("u") == tid


def test_new_thread_becomes_active_and_resets_conversation_state():
    st = Store()
    st.set_lang("u", "hinglish", "", 0, "deva")
    st.set_pending_confirm("u", {"p": "1"})
    old = st.active_thread("u")
    t = st.create_thread("u")
    assert st.active_thread("u") == t.thread_id != old
    assert st.get_state("u")["lang_pref"] == "" and st.get_pending_confirm("u") is None            # a fresh start is fresh


def test_ensure_thread_rules_same_as_a_chat_id_elsewhere():
    st = Store()
    mine = st.create_thread("u")
    assert st.ensure_thread("u", mine.thread_id).thread_id == mine.thread_id                        # yours: use it
    assert st.ensure_thread("u", None).thread_id == st.active_thread("u")                            # none: the active one
    made = st.ensure_thread("u", "th_clientmade1")                                                   # unused id in the right shape: created
    assert made.user_id == "u" and st.ensure_thread("u", "th_clientmade1").thread_id == "th_clientmade1"
    with pytest.raises(ThreadAccessDenied):                                                          # somebody else's: refused, NOT recreated
        st.ensure_thread("other", mine.thread_id)
    with pytest.raises(ValueError):
        st.ensure_thread("u", "not-a-thread")


def test_you_cannot_write_into_someone_elses_thread():
    st = Store()
    t = st.create_thread("alice")
    with pytest.raises(ThreadAccessDenied):
        st.add_event("bob", "chat", "user", "hi", thread_id=t.thread_id)
    with pytest.raises(ThreadNotFound):
        st.require_thread("alice", "th_doesnotexist")


def test_archiving_the_active_thread_falls_back_to_another_or_makes_one():
    st = Store()
    a = st.create_thread("u")
    st.archive_thread("u", a.thread_id)
    new_active = st.active_thread("u")
    assert new_active != a.thread_id and not st.get_thread(new_active).archived


def test_list_threads_has_title_preview_count_and_active_flag():
    st = Store()
    a = st.create_thread("u")
    chat(st, "u", "meri dukaan Surat mein hai", a.thread_id)
    chat(st, "u", "achha, kaisi chal rahi hai?", a.thread_id, role="sara")
    b = st.create_thread("u")
    rows = {r["thread_id"]: r for r in st.list_threads("u")}
    assert rows[a.thread_id]["title"] == "meri dukaan Surat mein hai" and rows[a.thread_id]["messages"] == 2
    assert rows[a.thread_id]["preview"].startswith("achha") and not rows[a.thread_id]["active"]
    assert rows[b.thread_id]["active"] and rows[b.thread_id]["messages"] == 0


# ====================================================================================== context assembly
def test_a_fresh_thread_has_no_history_but_keeps_what_sara_knows():
    st = Store()
    a = st.create_thread("u")
    chat(st, "u", "meri dukaan Surat mein hai", a.thread_id)
    st.add_memory("u", "shop", "Saree shop in Surat")
    b = st.create_thread("u")
    chat(st, "u", "hello", b.thread_id)
    v = st.prompt_view("u", thread_id=b.thread_id)
    assert [e.text for e in v.events] == ["hello"] and [m.value for m in v.memories] == ["Saree shop in Surat"]
    assert [e.text for e in st.prompt_view("u", thread_id=a.thread_id).events] == ["meri dukaan Surat mein hai"]   # and not the other way round


def test_a_thread_with_memory_off_reads_no_memories_and_writes_none():
    st = Store()
    st.add_memory("u", "shop", "Saree shop in Surat")
    t = st.create_thread("u", memory=False)
    e = chat(st, "u", "secret plan: expand to Nashik", t.thread_id)
    assert st.prompt_view("u", thread_id=t.thread_id).memories == []
    assert e.id not in [x.id for x in st.user_events_after("u", 0)]                                  # extraction can never read it


def test_context_is_assembled_up_to_the_chosen_message():
    st = Store()
    t = st.create_thread("u")
    ms = [chat(st, "u", f"m{i}", t.thread_id, role="user" if i % 2 == 0 else "sara") for i in range(5)]
    v = st.prompt_view("u", thread_id=t.thread_id, upto_event_id=ms[2].id)
    assert [e.text for e in v.events] == ["m0", "m1", "m2"]
    assert [e.text for e in st.prompt_view("u", 2, thread_id=t.thread_id).events] == ["m3", "m4"]        # window still applies


def test_edited_away_messages_are_gone_from_every_prompt_and_from_extraction():
    st = Store()
    t = st.create_thread("u")
    a = chat(st, "u", "5 lakh ka loan chahiye", t.thread_id)
    chat(st, "u", "kitne saal ke liye?", t.thread_id, role="sara")
    c = chat(st, "u", "3 saal", t.thread_id)
    gone = st.archive_from("u", t.thread_id, c.message_id)
    assert gone == [c.id]
    assert [e.text for e in st.prompt_view("u", thread_id=t.thread_id).events] == ["5 lakh ka loan chahiye", "kitne saal ke liye?"]
    assert c.id not in [e.id for e in st.user_events_after("u", 0)]
    assert st.get_event(c.id).archived                                                              # kept for audit, not deleted


def test_forget_reaches_every_thread_not_just_the_one_it_was_said_in():
    st = Store()
    a = st.create_thread("u")
    chat(st, "u", "meri beti ki shaadi February mein hai", a.thread_id)
    b = st.create_thread("u")
    st.add_memory("u", "wedding", "Daughter's wedding in February")
    removed = st.forget("u", ["shaadi", "wedding"])
    assert removed["memories"] and st.events("u", thread_id=a.thread_id)[0].redacted
    assert st.prompt_view("u", thread_id=a.thread_id).events == [] and st.prompt_view("u", thread_id=b.thread_id).memories == []


# ====================================================================================== idempotent client ids
def test_the_same_client_message_id_is_one_message_not_two():
    st = Store()
    t = st.create_thread("u")
    first = st.add_event("u", "chat", "user", "hello", thread_id=t.thread_id, client_id="c-1")
    again = st.add_event("u", "chat", "user", "hello", thread_id=t.thread_id, client_id="c-1")
    assert first == again and len(st.events("u", thread_id=t.thread_id)) == 1
    other = st.create_thread("u")
    assert st.add_event("u", "chat", "user", "hello", thread_id=other.thread_id, client_id="c-1") != first   # ids are per thread


# ====================================================================================== migration of an old database
def test_a_database_from_before_threads_is_migrated_not_lost(tmp_path):
    path = str(tmp_path / "old.db")
    db = sqlite3.connect(path)
    db.executescript("""
    CREATE TABLE events(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, ts REAL NOT NULL, channel TEXT NOT NULL, role TEXT NOT NULL,
      kind TEXT NOT NULL DEFAULT 'msg', text TEXT NOT NULL DEFAULT '', call_id TEXT, turn_id TEXT, lang TEXT,
      interrupted INTEGER NOT NULL DEFAULT 0, redacted INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE user_state(user_id TEXT PRIMARY KEY, lang_pref TEXT NOT NULL DEFAULT '', lang_cand TEXT NOT NULL DEFAULT '',
      lang_streak INTEGER NOT NULL DEFAULT 0, script TEXT NOT NULL DEFAULT 'latin', last_contact REAL, extracted_upto INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE calls(call_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, started_at REAL NOT NULL, ended_at REAL, end_reason TEXT);
    INSERT INTO events(user_id,ts,channel,role,text) VALUES('asha',1,'chat','user','namaste'),('ravi',2,'chat','user','hello'),('asha',3,'chat','sara','ji boliye');
    INSERT INTO calls(call_id,user_id,started_at) VALUES('c1','asha',1);
    """)
    db.commit(); db.close()
    st = Store(path)
    asha = st.events("asha")
    assert [e.text for e in asha] == ["namaste", "ji boliye"] and [e.seq for e in asha] == [1, 2] and asha[0].thread_id == asha[1].thread_id
    assert st.events("ravi")[0].thread_id != asha[0].thread_id                                       # a thread per user
    assert st.active_thread("asha") == asha[0].thread_id
    assert [e.text for e in st.prompt_view("asha").events] == ["namaste", "ji boliye"]
    assert Store(path).events("asha")[0].message_id == asha[0].message_id                           # re-opening changes nothing


# ====================================================================================== through the brain
@pytest.fixture
def env(make_env):
    def extract(system, user):
        if "daughter" in user.lower() or "shaadi" in user.lower():
            return {"ops": [{"op": "add", "key": "wedding", "value": "Daughter's wedding in March", "source_event_id": 1, "event_date": None}]}
        return {"ops": []}
    return make_env(lambda c: "Theek hai.", json_handler=json_router(extract=extract))


async def turn_in(env, tid, text, channel="chat"):
    eid = env.store.add_event("u1", channel, "user", text, thread_id=tid)
    return await env.brain.run_turn("u1", channel, [env.store.get_event(eid)])


async def test_the_model_sees_only_this_threads_history(env):
    a = env.store.create_thread("u1")
    await turn_in(env, a.thread_id, "meri dukaan Pune mein hai")
    b = env.store.create_thread("u1")
    await turn_in(env, b.thread_id, "namaste, naya sawaal hai")
    seen = env.llm.calls[-1].user_specific
    assert "naya sawaal" in seen and "Pune" not in seen                                              # nothing leaks across threads
    await turn_in(env, a.thread_id, "aur ek baat")
    assert "Pune" in env.llm.calls[-1].user_specific and "naya sawaal" not in env.llm.calls[-1].user_specific


async def test_a_fresh_thread_still_knows_what_sara_learned_but_not_the_conversation(env):
    a = env.store.create_thread("u1")
    eid = env.store.add_event("u1", "chat", "user", "meri beti ki shaadi March mein hai", thread_id=a.thread_id)
    await M.extract_memories(env.llm, env.store, "u1")
    b = env.store.create_thread("u1")
    await turn_in(env, b.thread_id, "hello")
    seen = env.llm.calls[-1].user_specific
    assert "Daughter's wedding in March" in seen and "beti ki shaadi March mein hai" not in seen    # the memory, not the chat


async def test_a_memory_off_thread_sees_no_memories_and_teaches_none(env):
    env.store.add_memory("u1", "shop", "Saree shop in Surat")
    t = env.store.create_thread("u1", memory=False)
    await turn_in(env, t.thread_id, "meri beti ki shaadi March mein hai")
    assert "Saree shop" not in env.llm.calls[-1].user_specific
    assert await M.extract_memories(env.llm, env.store, "u1") == 0 and [m.key for m in env.store.active_memories("u1")] == ["shop"]


async def test_a_turn_is_assembled_up_to_its_own_message_not_later_ones(env):
    t = env.store.create_thread("u1")
    e1 = env.store.get_event(env.store.add_event("u1", "chat", "user", "pehla sawaal", thread_id=t.thread_id))
    env.store.add_event("u1", "chat", "user", "baad ka sawaal", thread_id=t.thread_id)              # arrived after the turn's trigger
    await env.brain.run_turn("u1", "chat", [e1])
    seen = env.llm.calls[-1].user_specific
    assert "pehla sawaal" in seen and "baad ka sawaal" not in seen


async def test_the_trace_records_which_thread_and_messages_a_turn_answered(env):
    t = env.store.create_thread("u1")
    eid = env.store.add_event("u1", "chat", "user", "namaste", thread_id=t.thread_id)
    r = await env.brain.run_turn("u1", "chat", [env.store.get_event(eid)])
    assert r.trace["thread_id"] == t.thread_id and r.trace["message_ids"] == [f"{t.thread_id}:1"]


async def test_a_fresh_thread_does_not_say_it_has_been_days_since_you_last_spoke(env):
    old = env.store.create_thread("u1")
    env.store.add_event("u1", "chat", "user", "purani baat", thread_id=old.thread_id, ts=time.time() - 5 * 86400)
    fresh = env.store.create_thread("u1")
    await turn_in(env, fresh.thread_id, "hello")
    assert "since you last spoke" not in env.llm.calls[-1].final_system


# ====================================================================================== the actor per (user, thread)
async def test_two_threads_of_one_user_are_independent_conversations(make_env):
    env = make_env(lambda c: "Ji." if "ek" in c.last_user_text else "Haan.", json_handler=json_router())
    a, b = env.store.create_thread("u1", make_active=False), env.store.create_thread("u1")
    aa, ab = env.hub.get("u1", a.thread_id), env.hub.get("u1", b.thread_id)
    assert aa is not ab and aa.thread_id == a.thread_id and env.hub.get("u1") is ab                  # no id = the active thread
    await aa.submit("ek baat")
    await ab.submit("do baat")
    await asyncio.gather(aa.idle(), ab.idle())
    ta = [e.text for e in env.store.events("u1", thread_id=a.thread_id)]
    tb = [e.text for e in env.store.events("u1", thread_id=b.thread_id)]
    assert ta == ["ek baat", "Ji."] and tb == ["do baat", "Haan."]


async def test_a_retried_message_gets_one_reply_not_two(make_env):
    env = make_env(lambda c: "Theek hai.", json_handler=json_router())
    actor = env.actor()
    first = await actor.submit("namaste", client_message_id="c-77")
    again = await actor.submit("namaste", client_message_id="c-77")                                    # the client retried after a timeout
    await actor.idle()
    assert first == again
    evs = env.store.events("u1", thread_id=actor.thread_id)
    assert [e.role for e in evs] == ["user", "sara"] and len(env.llm.calls) == 1


async def test_events_the_ui_receives_carry_thread_and_message_ids(make_env):
    env = make_env(lambda c: "Theek hai.", json_handler=json_router())
    actor = env.actor()
    got = []
    actor.subscribe(got.append)
    await actor.submit("namaste")
    await actor.idle()
    user, sara = next(m for m in got if m["type"] == "user"), next(m for m in got if m["type"] == "sara")
    assert user["thread_id"] == sara["thread_id"] == actor.thread_id
    assert user["message_id"].endswith(":1") and sara["message_id"].endswith(":2") and sara["covers_message_ids"] == [user["message_id"]]


async def test_stop_drops_the_draft_and_sends_no_reply(make_env):
    env = make_env(lambda c: "Ek lamba jawab jo dheere dheere aa raha hai.", json_handler=json_router(), delay=0.05, debounce_s=0.01)
    actor = env.actor()
    await actor.submit("namaste")
    await asyncio.sleep(0.15)                                                                          # the model is mid-draft
    assert actor.busy
    assert await actor.stop() is True
    await asyncio.sleep(0.2)
    assert not actor.busy and [e.role for e in env.store.events("u1", thread_id=actor.thread_id)] == ["user"]   # the message stays, unanswered


async def test_stop_with_nothing_running_is_harmless(make_env):
    env = make_env(lambda c: "Theek hai.", json_handler=json_router())
    assert await env.actor().stop() is False


def test_another_users_thread_cannot_be_reached_through_the_hub(make_env):
    env = make_env(lambda c: "x", json_handler=json_router())
    t = env.store.create_thread("alice")
    with pytest.raises(ThreadAccessDenied):
        env.hub.get("bob", t.thread_id)


# ====================================================================================== a call lives inside a thread
async def test_a_call_logs_into_its_thread_and_shares_that_threads_history(make_env):
    from sara.voice.core import CallSession
    env = make_env(lambda c: "Ji boliye.", json_handler=json_router(), llm_filler_after_s=5.0)
    chat_thread = env.store.create_thread("u1")
    other = env.store.create_thread("u1")
    env.store.add_event("u1", "chat", "user", "meri dukaan Surat mein hai", thread_id=chat_thread.thread_id)
    session = CallSession(env.settings, env.brain, env.hub.get("u1", chat_thread.thread_id), env.store)
    await session.start()
    ev = await session.on_user_utterance("main kya bechti hoon?")
    assert ev.thread_id == chat_thread.thread_id and ev.message_id == f"{chat_thread.thread_id}:3"      # 1 = the chat message, 2 = "call started" (system events are numbered too)
    said = []

    async def speak(t): said.append(t)
    await session.respond(speak)
    assert "Surat" in env.llm.calls[-1].user_specific                                                  # the call sees that thread's chat
    assert env.store.events("u1", thread_id=other.thread_id) == []                                     # and nothing landed in the other thread
    call = env.store._q("SELECT thread_id FROM calls WHERE call_id=?", (session.call_id,)).fetchone()
    assert call["thread_id"] == chat_thread.thread_id
