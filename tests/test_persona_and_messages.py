"""Sara's gender (a woman by default; switchable through the API only), what is saved with every message, generated chat titles, the /api/chats routes,
and what happens when the model stops answering on a call."""
from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient

from sara import persona, templates as T
from sara import prompt as P
from sara.app import create_app
from sara.config import Settings
from sara.guard import GuardContext, check
from sara.llm import ScriptedLLM, make_llm
from sara.store import Store
from sara.voice.core import CallSession

from .helpers import emi_handler, json_router


# ---------------------------------------------------------------- persona
def test_sara_is_a_woman_for_everyone_by_default():
    st = Store(":memory:")
    assert {st.get_profile(u).persona_gender for u in ("demo", "asha", "ravi", "someone_new")} == {"female"}


def test_a_profile_can_be_changed_and_survives_a_restart(tmp_path):
    path = str(tmp_path / "p.db")
    Store(path).set_profile("asha", persona_gender="male")
    assert Store(path).get_profile("asha").persona_gender == "male"
    assert Store(path).get_profile("ravi").persona_gender == "female"        # one person's setting is theirs alone


@pytest.mark.parametrize("lang", ["en", "hinglish", "hi"])
def test_every_canned_line_is_masculine_for_a_man_and_unchanged_for_a_woman(lang):
    script = "deva" if lang == "hi" else "latin"
    fem = re.compile(r"(ungi\b|rahi (hoon|hu|hun)\b|karti (hoon|hu)\b|ूँगी|ूंगी|रही हूँ|रही हूं|करती हूँ)")
    for name in T._T:
        man = T.line(name, "hinglish" if lang == "hinglish" else lang, script, "male")
        assert not fem.search(man), (name, man)
        woman = T.line(name, "hinglish" if lang == "hinglish" else lang, script, "female")
        assert woman == T.line(name, "hinglish" if lang == "hinglish" else lang, script)


def test_awaaz_nahi_aa_rahi_stays_because_the_voice_is_not_the_speaker():
    man = T.line("idle_bye", "hinglish", "latin", "male")
    assert "Awaaz nahi aa rahi" in man and "kar raha hoon" in man


def test_the_prompt_tells_the_model_which_grammar_to_use():
    assert "man" in persona.self_line("male") and "main karta hoon" in persona.self_line("male")
    assert "woman" in persona.self_line("female") and "main karti hoon" in persona.self_line("female")
    assert "bataungi" not in P.PERSONA and "karta hoon" not in P.PERSONA              # the shared (cached) prefix no longer fixes a gender


def test_the_guard_accepts_the_right_grammar_and_flags_the_other():
    f = GuardContext(today=__import__("datetime").date(2026, 12, 14), allowed={}, persona_gender="female")
    m = GuardContext(today=__import__("datetime").date(2026, 12, 14), allowed={}, persona_gender="male")
    assert check("Main aapki madad karungi.", f).ok and not check("Main aapki madad karunga.", f).ok
    assert check("Main aapki madad karunga.", m).ok
    bad = check("Main aapki madad karungi.", m)
    assert not bad.ok and "feminine_self_reference" in bad.violations


async def test_a_turn_for_ravi_is_told_to_speak_as_a_man_and_one_for_asha_as_a_woman(make_env):
    env = make_env(lambda c: "Theek hai.", json_handler=json_router())
    env.store.set_profile("ravi", persona_gender="male")
    for user in ("asha", "ravi"):
        a = env.actor(user)
        await a.submit("namaste")
        await a.idle()
    finals = [c.final_system for c in env.llm.calls]
    assert any("speak as a woman" in f for f in finals) and any("speak as a man" in f for f in finals)


async def test_the_failure_line_for_ravi_is_masculine(make_env):
    env = make_env(lambda c: "x", json_handler=json_router())
    env.store.set_profile("ravi", persona_gender="male")
    s = CallSession(env.settings, env.brain, env.actor("ravi"), env.store)
    s.fail_streak = 3
    line, give_up = s.failure_line()
    assert give_up
    man = T.line("error_giveup", "hinglish", "latin", "male")
    assert "kar raha hoon" in man and "kar rahi" not in man


def test_the_call_voice_follows_the_profile(make_env):
    env = make_env(lambda c: "x", json_handler=json_router())
    env.store.set_profile("ravi", persona_gender="male")
    assert CallSession(env.settings, env.brain, env.actor("asha"), env.store).tts_voice() == env.settings.tts_voice
    assert CallSession(env.settings, env.brain, env.actor("ravi"), env.store).tts_voice() == env.settings.tts_voice_male


# ---------------------------------------------------------------- failures on a call
async def test_the_error_line_escalates_and_the_third_failure_ends_the_call(make_env):
    env = make_env(lambda c: "x", json_handler=json_router())
    s = CallSession(env.settings, env.brain, env.actor("asha"), env.store)
    lines = []
    for _ in range(3):
        s.note_failure("llm_unavailable")
        lines.append(s.failure_line())
    assert len({l for l, _ in lines}) == 3                                           # never the same apology twice in a row
    assert [g for _, g in lines] == [False, False, True]


def test_there_is_a_real_backup_model_by_default(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    s = Settings(llm="openai", db_path=":memory:")
    llm = make_llm(s)
    assert len(llm.backends) == 2 and llm.backends[1].model != llm.backends[0].model
    assert len(make_llm(s.with_(fallback_model="none")).backends) == 1


# ---------------------------------------------------------------- what is saved with each message
async def test_user_and_assistant_messages_are_saved_with_parts_and_metadata(make_env):
    env = make_env(emi_handler(), json_handler=json_router())
    a = env.actor("asha")
    await a.submit("5 lakh, 12% saal, 3 saal ka EMI?", source="web")
    await a.idle()
    user, sara = [e for e in env.store.events("asha", thread_id=a.thread_id)][:2]
    assert user.meta["input"] == "text" and user.meta["source"] == "web" and user.meta["answered_by"] == sara.message_id
    assert sara.meta["covers_message_ids"] == [user.message_id] and sara.meta["persona"]["gender"] == "female"
    assert sara.meta["language"]["lang"] and "total_ms" in sara.meta["latency_ms"]
    assert sara.meta["tools"][0]["name"] == "calc_emi"
    kinds = [p["type"] for p in sara.parts]
    assert kinds == ["tool-call", "text"] and sara.parts[0]["output"]["emi"] and sara.parts[1]["text"] == sara.text


async def test_the_metadata_shows_up_over_the_api_and_the_socket(make_env):
    env = make_env(lambda c: "Ji, batao.", json_handler=json_router())
    env.store.set_profile("ravi", persona_gender="male")
    a = env.actor("ravi")
    got = []
    a.subscribe(got.append)
    await a.submit("namaste")
    await a.idle()
    sara = next(m for m in got if m["type"] == "sara")
    assert sara["metadata"]["persona"]["gender"] == "male" and sara["parts"][-1]["type"] == "text"


# ---------------------------------------------------------------- titles
async def test_a_chat_is_named_by_the_model_after_the_first_exchange_and_a_typed_title_wins(make_env):
    def j(system, user):
        if "You name chats" in system:
            return {"title": "Loan application documents."}
        return json_router()(system, user)
    env = make_env(lambda c: "Ji, batao.", json_handler=j)
    a = env.actor("asha")
    await a.submit("go ahead")
    await a.idle()
    th = env.store.get_thread(a.thread_id)
    assert th.title == "Loan application documents" and th.title_source == "generated"
    env.store.rename_thread("asha", a.thread_id, "My own name")
    assert not env.store.set_generated_title("asha", a.thread_id, "Something else") and env.store.get_thread(a.thread_id).title == "My own name"


async def test_a_failed_title_call_leaves_the_first_words_as_a_stand_in(make_env):
    def j(system, user):
        if "You name chats" in system:
            raise RuntimeError("boom")
        return json_router()(system, user)
    env = make_env(lambda c: "Ji.", json_handler=j)
    a = env.actor("asha")
    await a.submit("shop ka rent kitna dun")
    await a.idle()
    th = env.store.get_thread(a.thread_id)
    assert th.title == "shop ka rent kitna dun" and th.title_source == "fallback"


# ---------------------------------------------------------------- routes
@pytest.fixture
def client(tmp_path):
    s = Settings(db_path=str(tmp_path / "t.db"), debounce_s=0.05, debounce_max_s=0.3, llm="scripted", generate_titles=False)
    llm = ScriptedLLM(lambda c: "Ji, bilkul. Batao kya chahiye?", json_router())
    with TestClient(create_app(s, llm)) as c:
        yield c


def test_the_page_is_served_at_chat_urls(client):
    assert client.get("/chat/th_abcdef1234").status_code == 200 and "Sara" in client.get("/chat").text


def test_chat_list_has_the_pagination_envelope_and_hides_blank_chats(client):
    a = client.post("/api/chats", json={"user_id": "u", "title": "One"}).json()
    client.post("/api/chats/%s/messages" % a["thread_id"], json={"user_id": "u", "text": "namaste"})
    client.post("/api/chats", json={"user_id": "u"})                                    # blank, and now the active one
    client.post("/api/chats", json={"user_id": "u"})                                    # another blank
    body = client.get("/api/chats?user_id=u").json()
    assert set(body) == {"data", "pagination"} and set(body["pagination"]) == {"limit", "has_more", "total_count"}
    titled = [c for c in body["data"] if c["messages"]]
    assert len(titled) == 1 and sum(1 for c in body["data"] if not c["messages"]) <= 1        # only the active blank one is shown


def test_new_chat_reuses_a_blank_active_chat_when_asked(client):
    first = client.post("/api/chats", json={"user_id": "r", "reuse_empty": True})
    again = client.post("/api/chats", json={"user_id": "r", "reuse_empty": True})
    assert first.json()["thread_id"] == again.json()["thread_id"] and again.json()["reused"] is True and again.status_code == 200
    assert client.post("/api/chats", json={"user_id": "r"}).json()["thread_id"] != first.json()["thread_id"]       # without the flag a new one is made


def test_search_finds_chats_by_what_was_said(client):
    a = client.post("/api/chats", json={"user_id": "s"}).json()["thread_id"]
    client.post(f"/api/chats/{a}/messages", json={"user_id": "s", "text": "my saree shop in Surat"})
    import time; time.sleep(0.6)
    hits = client.get("/api/chats?user_id=s&search=surat").json()["data"]
    assert [h["thread_id"] for h in hits] == [a] and client.get("/api/chats?user_id=s&search=zzzz").json()["data"] == []


def test_delete_archives_and_both_route_names_work(client):
    a = client.post("/api/threads", json={"user_id": "d"}).json()["thread_id"]
    client.post(f"/api/chats/{a}/messages", json={"user_id": "d", "text": "hello"})
    assert client.get(f"/api/threads/{a}?user_id=d").json()["thread_id"] == a and client.get(f"/api/chats/{a}?user_id=d").json()["thread_id"] == a
    r = client.delete(f"/api/chats/{a}?user_id=d")
    assert r.json()["success"] is True and client.get(f"/api/chats/{a}/messages?user_id=d").status_code == 200
    assert a not in [c["thread_id"] for c in client.get("/api/chats?user_id=d").json()["data"]]
    assert client.delete("/api/chats/th_nothere123?user_id=d").json()["code"] == "THREAD_NOT_FOUND"


def test_a_message_has_parts_and_metadata_and_a_single_message_route(client):
    a = client.post("/api/chats", json={"user_id": "m"}).json()["thread_id"]
    mid = client.post(f"/api/chats/{a}/messages", json={"user_id": "m", "text": "namaste"}).json()["message_id"]
    import time; time.sleep(0.7)
    msgs = client.get(f"/api/chats/{a}/messages?user_id=m").json()
    u, s_ = msgs[0], msgs[1]
    assert u["message_id"] == mid and u["parts"] == [{"type": "text", "text": "namaste"}] and u["metadata"]["input"] == "text" and u["metadata"]["source"] == "api"
    assert s_["metadata"]["covers_message_ids"] == [mid] and s_["created_at"] and s_["updated_at"] and s_["deleted"] is False
    one = client.get(f"/api/chats/{a}/messages/{s_['message_id']}?user_id=m").json()
    assert one["metadata"] == s_["metadata"]
    assert client.get(f"/api/chats/{a}/messages/th_other00001:1?user_id=m").json()["code"] == "MESSAGE_NOT_FOUND"


def test_profile_routes_set_the_companion_gender(client):
    assert client.get("/api/profile?user_id=ravi").json() == {"user_id": "ravi", "persona_gender": "female", "tts_voice": "priya"}
    assert client.get("/api/profile?user_id=asha").json()["persona_gender"] == "female" and client.get("/api/profile?user_id=asha").json()["tts_voice"] == "priya"
    assert client.put("/api/profile", json={"user_id": "asha", "persona_gender": "male"}).json()["tts_voice"] == "shubh"
    assert client.put("/api/profile", json={"user_id": "asha", "persona_gender": "robot"}).json()["code"] == "INVALID_GENDER"


# ---------------------------------------------------------------- review fixes
def test_grammar_repair_works_both_ways():
    assert persona.repair("Main aapki madad karungi, main sun rahi hoon.", "male") == "Main aapki madad karunga, main sun raha hoon."
    assert persona.repair("Main aapki madad karunga, main sun raha hoon.", "female") == "Main aapki madad karungi, main sun rahi hoon."
    assert persona.repair("मैं बताऊँगा, मैं समझता हूँ।", "female") == "मैं बताऊँगी, मैं समझती हूँ।"
    assert persona.repair("Awaaz nahi aa rahi.", "male") == "Awaaz nahi aa rahi."          # not about the speaker: untouched


async def test_after_a_switch_a_chat_reply_in_the_old_grammar_is_repaired_not_replaced(make_env):
    env = make_env(lambda c: "Main aapki madad karungi, bataiye.", json_handler=json_router())     # the model copies the old history
    env.store.set_profile("asha", persona_gender="male")
    a = env.actor("asha")
    await a.submit("namaste")
    await a.idle()
    sara = [e for e in env.store.events("asha", thread_id=a.thread_id) if e.role == "sara"][-1]
    assert sara.text == "Main aapki madad karunga, bataiye."                                      # fixed in place, not the generic fallback


async def test_after_a_switch_a_spoken_sentence_is_repaired_before_it_is_spoken(make_env):
    env = make_env(lambda c: "Haan, main sun rahi hoon. Bataiye kya hua?", json_handler=json_router())
    env.store.set_profile("ravi", persona_gender="male")
    s = CallSession(env.settings, env.brain, env.actor("ravi"), env.store)
    spoken = []
    async def say(t): spoken.append(t)
    ev = await s.on_user_utterance("hello")
    res = await env.brain.run_turn("ravi", "voice", [ev], on_sentence=say)
    assert "sun raha hoon" in " ".join(spoken) and "rahi" not in " ".join(spoken) and "gender_repaired" in res.faults
    assert not res.fallback


def test_editing_a_message_takes_back_what_sara_learned_from_it():
    st = Store(":memory:")
    t = st.create_thread("u").thread_id
    e1 = st.add_event("u", "chat", "user", "meri dukaan Pune mein hai", thread_id=t)
    m1 = st.add_memory("u", "shop_city", "Pune", source_event_id=e1)
    e2 = st.add_event("u", "chat", "user", "nahi, Nashik mein hai", thread_id=t)
    m2 = st.add_memory("u", "shop_city", "Nashik", source_event_id=e2)                 # the correction superseded Pune
    st.archive_from("u", t, st.get_event(e2).message_id)                                # the user edits the correction away
    assert [m.value for m in st.active_memories("u")] == ["Pune"]                       # Nashik retracted, Pune back
    assert {m.id: m.status for m in st.all_memories("u")}[m2] == "retracted"


def test_an_extraction_that_finishes_after_the_edit_writes_nothing():
    st = Store(":memory:")
    t = st.create_thread("u").thread_id
    e1 = st.add_event("u", "chat", "user", "beti ki shaadi March mein", thread_id=t)
    st.archive_from("u", t, st.get_event(e1).message_id)
    assert st.add_memory("u", "wedding", "March", source_event_id=e1) == 0 and st.active_memories("u") == []


async def test_a_chat_without_memory_makes_no_title_call(make_env):
    titles = []
    def j(system, user):
        if "You name chats" in system:
            titles.append(user)
            return {"title": "X"}
        return json_router()(system, user)
    env = make_env(lambda c: "Ji.", json_handler=j)
    t = env.store.create_thread("asha", memory=False)
    a = env.hub.get("asha", t.thread_id)
    await a.submit("mera private sawaal hai")
    await a.idle()
    assert titles == [] and env.store.get_thread(t.thread_id).title_source == "fallback"


async def test_one_title_call_per_chat_unless_the_opener_was_too_vague(make_env):
    calls = []
    def j(system, user):
        if "You name chats" in system:
            calls.append(user)
            return {"title": "Loan help"}
        return json_router()(system, user)
    env = make_env(lambda c: "Ji.", json_handler=j)
    clear = env.actor("asha")
    for m in ("mujhe dukaan ke liye loan chahiye", "kitna milega", "theek hai"):
        await clear.submit(m); await clear.idle()
    assert len(calls) == 1
    calls.clear()
    vague = env.actor("ravi")
    for m in ("go ahead", "loan ke documents chahiye", "theek hai"):
        await vague.submit(m); await vague.idle()
    assert len(calls) == 2                                                               # renamed once the chat says what it is about


def test_bad_paging_is_refused_and_the_alias_is_not_listed_twice(client):
    assert client.get("/api/chats?user_id=u&page=0").status_code == 422
    assert client.get("/api/chats?user_id=u&limit=500").status_code == 422
    paths = client.get("/openapi.json").json()["paths"]
    assert "/api/chats" in paths and not any(p.startswith("/api/threads") for p in paths)
    assert client.get("/api/threads?user_id=u").status_code == 200                      # the alias still works
