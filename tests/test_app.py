"""The HTTP / WebSocket surface, end to end with a scripted model."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from sara.app import create_app
from sara.config import Settings
from sara.llm import ScriptedLLM

from .helpers import json_router


@pytest.fixture
def client(tmp_path):
    s = Settings(db_path=str(tmp_path / "t.db"), debounce_s=0.05, debounce_max_s=0.3, llm="scripted")
    llm = ScriptedLLM(lambda c: "Ji, bilkul. Batao kya chahiye?", json_router())
    with TestClient(create_app(s, llm)) as c:
        yield c


def test_health_and_index(client):
    h = client.get("/api/health").json()
    assert h["kb_facts"] > 20 and "voice" in h
    r = client.get("/")
    assert r.status_code == 200 and "Sara" in r.text


def test_chat_over_websocket_and_history(client):
    with client.websocket_connect("/ws?user_id=t1") as ws:
        assert json.loads(ws.receive_text())["type"] == "hello"
        ws.send_text(json.dumps({"type": "message", "text": "namaste"}))
        got = []
        for _ in range(20):
            m = json.loads(ws.receive_text())
            got.append(m)
            if m["type"] == "sara":
                break
        assert [m["type"] for m in got if m["type"] in ("user", "sara")] == ["user", "sara"]
        assert got[-1]["bubbles"] and got[-1]["channel"] == "chat"
    hist = client.get("/api/history?user_id=t1").json()
    assert [h["role"] for h in hist] == ["user", "sara"]


def test_users_are_isolated(client):
    client.post("/api/chat", json={"user_id": "a", "text": "hi"})
    import time; time.sleep(0.6)
    assert client.get("/api/history?user_id=b").json() == []


def test_offer_refused_cleanly_without_voice_keys(client, monkeypatch):
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    r = client.post("/api/offer", json={"sdp": "x", "type": "offer"})
    assert r.status_code in (503, 404)


# ---- a deliberate hang-up must not be answered with "sorry, the call dropped" when the person calls back ----
def test_a_drop_is_resumable_but_a_hang_up_is_not(client):
    v = client.app.state.voice
    if v is None:
        pytest.skip("voice extra not installed")
    v.note_end("u9", "call-1", now=100.0)                       # connection dropped
    assert v.resumable("u9", now=110.0) == "call-1"
    assert v.resumable("u9", now=140.0) is None                 # window is 30 s
    v.user_hung_up("u9")                                        # the browser says: they pressed Hang up
    v.note_end("u9", "call-2", now=200.0)                       # the connection closes afterwards, as it always does
    assert v.resumable("u9", now=205.0) is None
    v.note_end("u9", "call-3", now=300.0)                       # a later genuine drop is resumable again
    assert v.resumable("u9", now=305.0) == "call-3"


def test_hangup_message_over_the_websocket(client):
    v = client.app.state.voice
    if v is None:
        pytest.skip("voice extra not installed")
    tid = client.app.state.store.active_thread("t2")
    v.note_end("t2", "call-1", thread_id=tid)
    with client.websocket_connect(f"/ws?user_id=t2&thread_id={tid}") as ws:
        assert json.loads(ws.receive_text())["type"] == "hello"
        ws.send_text(json.dumps({"type": "hangup"}))
        ws.send_text(json.dumps({"type": "typing"}))            # a later message proves the hangup was handled before it
        import time as _t
        for _ in range(50):
            if v.resumable("t2", thread_id=tid) is None:
                break
            _t.sleep(0.02)
    assert v.resumable("t2", thread_id=tid) is None


# ================================ threads over HTTP / WebSocket ================================
def wait_reply(client, tid, user, n_messages, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        msgs = client.get(f"/api/threads/{tid}/messages", params={"user_id": user}).json()
        if len(msgs) >= n_messages and msgs[-1]["role"] == "sara":
            return msgs
        time.sleep(0.05)
    raise AssertionError(f"no reply in {tid}: {msgs}")


import time


def new_thread(client, user="t1", **body):
    r = client.post("/api/threads", json={"user_id": user, **body})
    assert r.status_code == 201, r.text
    return r.json()


def test_create_list_get_rename_activate_archive(client):
    a = new_thread(client)
    b = new_thread(client, title="loan chat", memory=False)
    assert a["thread_id"].startswith("th_") and b["title"] == "loan chat" and b["memory"] is False
    rows = {r["thread_id"]: r for r in client.get("/api/threads", params={"user_id": "t1"}).json()}
    assert rows[b["thread_id"]]["active"] and not rows[a["thread_id"]]["active"]                       # the newest is active
    assert client.post(f"/api/threads/{a['thread_id']}/activate", json={"user_id": "t1"}).status_code == 200
    assert client.get(f"/api/threads/{a['thread_id']}", params={"user_id": "t1"}).json()["busy"] is False
    assert client.patch(f"/api/threads/{a['thread_id']}", json={"user_id": "t1", "title": "GST"}).json()["title"] == "GST"
    r = client.post(f"/api/threads/{a['thread_id']}/archive", json={"user_id": "t1"}).json()
    assert r["archived"] and r["active"] != a["thread_id"]
    assert a["thread_id"] not in [x["thread_id"] for x in client.get("/api/threads", params={"user_id": "t1"}).json()]
    assert a["thread_id"] in [x["thread_id"] for x in client.get("/api/threads", params={"user_id": "t1", "include_archived": True}).json()]


def test_a_message_returns_ids_and_a_retry_is_a_duplicate(client):
    t = new_thread(client)["thread_id"]
    first = client.post(f"/api/threads/{t}/messages", json={"user_id": "t1", "text": "namaste", "client_message_id": "c1"}).json()
    again = client.post(f"/api/threads/{t}/messages", json={"user_id": "t1", "text": "namaste", "client_message_id": "c1"}).json()
    assert first["message_id"] == f"{t}:1" and first["duplicate"] is False
    assert again["message_id"] == first["message_id"] and again["duplicate"] is True
    msgs = wait_reply(client, t, "t1", 2)
    assert [m["message_id"] for m in msgs] == [f"{t}:1", f"{t}:2"] and [m["role"] for m in msgs] == ["user", "sara"]    # ONE reply


def test_a_fresh_thread_starts_empty_while_the_old_one_keeps_its_history(client):
    old = new_thread(client)["thread_id"]
    client.post(f"/api/threads/{old}/messages", json={"user_id": "t1", "text": "meri dukaan Surat mein hai"})
    wait_reply(client, old, "t1", 2)
    fresh = new_thread(client)["thread_id"]
    assert client.get(f"/api/threads/{fresh}/messages", params={"user_id": "t1"}).json() == []
    assert len(client.get(f"/api/threads/{old}/messages", params={"user_id": "t1"}).json()) == 2
    ctx = client.get(f"/api/threads/{fresh}/context", params={"user_id": "t1"}).json()
    assert ctx["messages"] == [] and ctx["memory_enabled"] is True


def test_upto_assembles_context_at_a_message(client):
    t = new_thread(client)["thread_id"]
    client.post(f"/api/threads/{t}/messages", json={"user_id": "t1", "text": "pehla"})
    wait_reply(client, t, "t1", 2)
    client.post(f"/api/threads/{t}/messages", json={"user_id": "t1", "text": "doosra"})
    wait_reply(client, t, "t1", 4)
    at = client.get(f"/api/threads/{t}/context", params={"user_id": "t1", "upto": f"{t}:2"}).json()
    assert [m["message_id"] for m in at["messages"]] == [f"{t}:1", f"{t}:2"] and at["upto"] == f"{t}:2"
    msgs = client.get(f"/api/threads/{t}/messages", params={"user_id": "t1", "upto": f"{t}:3"}).json()
    assert [m["text"] for m in msgs][-1] == "doosra" and len(msgs) == 3


def test_editing_a_message_archives_it_and_everything_after(client):
    t = new_thread(client)["thread_id"]
    client.post(f"/api/threads/{t}/messages", json={"user_id": "t1", "text": "5 lakh ka loan"})
    wait_reply(client, t, "t1", 2)
    client.post(f"/api/threads/{t}/messages", json={"user_id": "t1", "text": "3 saal ke liye"})
    wait_reply(client, t, "t1", 4)
    r = client.post(f"/api/threads/{t}/messages/{t}:3/edit", json={"user_id": "t1", "text": "2 saal ke liye"}).json()
    assert r["archived"] == [f"{t}:3", f"{t}:4"] and r["message_id"] == f"{t}:5"                      # ids are not reused
    msgs = wait_reply(client, t, "t1", 4)
    assert [m["text"] for m in msgs][:3] == ["5 lakh ka loan", msgs[1]["text"], "2 saal ke liye"]
    ctx = client.get(f"/api/threads/{t}/context", params={"user_id": "t1"}).json()
    assert "3 saal ke liye" not in [m["text"] for m in ctx["messages"]]                                 # the old version is in no prompt


def test_only_your_own_messages_can_be_edited_and_only_in_their_thread(client):
    a, b = new_thread(client)["thread_id"], new_thread(client)["thread_id"]
    client.post(f"/api/threads/{a}/messages", json={"user_id": "t1", "text": "namaste"})
    wait_reply(client, a, "t1", 2)
    sara = client.post(f"/api/threads/{a}/messages/{a}:2/edit", json={"user_id": "t1", "text": "x"})
    assert sara.status_code == 404 and sara.json()["code"] == "MESSAGE_NOT_FOUND"                      # :2 is Sara's
    cross = client.post(f"/api/threads/{b}/messages/{a}:1/edit", json={"user_id": "t1", "text": "x"})
    assert cross.status_code == 404 and cross.json()["code"] == "MESSAGE_NOT_FOUND"                    # a message must belong to the path's thread


def test_error_codes_are_stable(client):
    t = new_thread(client, user="alice")["thread_id"]
    assert client.get("/api/threads/th_nothingnothing", params={"user_id": "alice"}).json()["code"] == "THREAD_NOT_FOUND"
    r = client.post(f"/api/threads/{t}/messages", json={"user_id": "bob", "text": "hi"})
    assert r.status_code == 403 and r.json()["code"] == "THREAD_ACCESS_DENIED"                          # exists, not yours: refused, not recreated
    assert client.get(f"/api/threads/{t}/messages", params={"user_id": "bob"}).status_code == 403
    assert client.post("/api/threads", json={"user_id": "bob", "thread_id": t}).status_code == 403
    assert client.post("/api/threads", json={"user_id": "bob", "thread_id": "bad id"}).json()["code"] == "INVALID_ID"
    assert client.post(f"/api/threads/{t}/messages", json={"user_id": "alice", "text": "  "}).json()["code"] == "EMPTY_MESSAGE"
    assert client.get(f"/api/threads/{t}/context", params={"user_id": "alice", "upto": "garbage"}).json()["code"] == "INVALID_ID"
    assert client.get(f"/api/threads/{t}/context", params={"user_id": "alice", "upto": f"{t}:99"}).json()["code"] == "MESSAGE_NOT_FOUND"


def test_a_client_can_mint_its_own_thread_id(client):
    r = client.post("/api/threads", json={"user_id": "t1", "thread_id": "th_clientmade9", "title": "mine"})
    assert r.status_code == 201 and r.json()["thread_id"] == "th_clientmade9"
    m = client.post("/api/threads/th_clientmade9/messages", json={"user_id": "t1", "text": "hello"}).json()
    assert m["message_id"] == "th_clientmade9:1"
    assert client.post("/api/threads", json={"user_id": "t1", "thread_id": "th_clientmade9"}).status_code == 201     # same owner: idempotent


def test_stop_route(client):
    t = new_thread(client)["thread_id"]
    assert client.post(f"/api/threads/{t}/stop", json={"user_id": "t1"}).json() == {"thread_id": t, "stopped": False}
    assert client.post(f"/api/threads/{t}/stop", json={"user_id": "bob"}).status_code == 403


def test_legacy_routes_use_the_active_thread_and_return_ids(client):
    t = new_thread(client, user="legacy")["thread_id"]
    r = client.post("/api/chat", json={"user_id": "legacy", "text": "namaste"}).json()
    assert r["thread_id"] == t and r["message_id"] == f"{t}:1"
    wait_reply(client, t, "legacy", 2)
    hist = client.get("/api/history", params={"user_id": "legacy"}).json()
    assert [h["message_id"] for h in hist] == [f"{t}:1", f"{t}:2"] and hist[0]["thread_id"] == t
    other = new_thread(client, user="legacy")["thread_id"]
    assert client.get("/api/history", params={"user_id": "legacy"}).json() == []                      # the new active thread is empty
    assert len(client.get("/api/history", params={"user_id": "legacy", "thread_id": t}).json()) == 2   # ...the old one is still there


def test_websocket_is_bound_to_a_thread_and_carries_ids(client):
    t = new_thread(client)["thread_id"]
    with client.websocket_connect(f"/ws?user_id=t1&thread_id={t}") as ws:
        hello = json.loads(ws.receive_text())
        assert hello["type"] == "hello" and hello["thread_id"] == t and hello["busy"] is False
        ws.send_text(json.dumps({"type": "message", "text": "namaste", "client_message_id": "w1"}))
        got = []
        for _ in range(30):
            m = json.loads(ws.receive_text())
            got.append(m)
            if m["type"] == "sara":
                break
    user = next(m for m in got if m["type"] == "user")
    assert user["thread_id"] == t and user["message_id"] == f"{t}:1" and got[-1]["message_id"] == f"{t}:2"


def test_websocket_to_someone_elses_thread_is_refused(client):
    t = new_thread(client, user="alice")["thread_id"]
    with client.websocket_connect(f"/ws?user_id=bob&thread_id={t}") as ws:
        m = json.loads(ws.receive_text())
        assert m["type"] == "error" and m["code"] == "THREAD_ACCESS_DENIED"
