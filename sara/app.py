"""HTTP/WebSocket front door. A thin adapter: it feeds the UserActor and relays its events.
No conversation logic lives here."""
from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse

from .actor import Hub
from .brain import Brain
from .config import ROOT, Settings, load_settings
from .kb import KnowledgeBase
from .llm import LLM, active_model, make_llm, resolve_mode
from . import messages as MSG
from . import persona
from .store import MessageNotFound, Store, ThreadAccessDenied, ThreadNotFound, split_message_id

log = logging.getLogger("sara.app")
WEB = ROOT / "web"


_event_json = MSG.message_json          # one shape for every message the API returns


def _err(status: int, code: str, message: str) -> JSONResponse:
    """One error shape everywhere: {"error": "...", "code": "..."} (codes are stable, messages are for people)."""
    return JSONResponse({"error": message, "code": code}, status_code=status)


def _guard(fn):
    """Map the store's id errors onto the same HTTP answers on every route."""
    import functools

    @functools.wraps(fn)
    async def wrapper(*a, **kw):
        try:
            return await fn(*a, **kw)
        except ThreadNotFound:
            return _err(404, "THREAD_NOT_FOUND", "No such thread.")
        except ThreadAccessDenied:
            return _err(403, "THREAD_ACCESS_DENIED", "That thread belongs to someone else. Start a new one.")
        except MessageNotFound:
            return _err(404, "MESSAGE_NOT_FOUND", "No such message in this thread.")
        except ValueError as e:
            return _err(400, "INVALID_ID", str(e))
    return wrapper


def create_app(settings: Settings | None = None, llm: LLM | None = None) -> FastAPI:
    s = settings or load_settings()
    store = Store(s.db_path)
    swept = store.sweep_open_calls()                       # calls left open by a crash
    kb = KnowledgeBase.load(s.kb_path)
    llm = llm or make_llm(s)
    brain = Brain(s, store, llm, kb)
    hub = Hub(brain, store, s)
    mode = "scripted" if llm.__class__.__name__ == "ScriptedLLM" else resolve_mode(s)

    voice = None
    try:                                                    # voice is an optional extra; chat never depends on it
        from .voice.session import VoiceService
        voice = VoiceService(s, brain, hub, store)
    except Exception as e:                                  # ImportError when pipecat isn't installed
        log.info("voice disabled: %s", e)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if mode == "offline":
            print("\n  *** OFFLINE DEMO MODE: no model credentials found. Replies are scripted. ***\n"
                  "  Set OPENAI_API_KEY (or ANTHROPIC_API_KEY / `ant auth login`) in .env for real Sara.\n")
        yield
        if voice:
            await voice.close()

    app = FastAPI(title="Sara", lifespan=lifespan)
    app.state.store, app.state.hub, app.state.brain, app.state.kb, app.state.voice = store, hub, brain, kb, voice

    @app.get("/")
    @app.get("/chat")
    @app.get("/chat/{thread_id}")
    async def index(thread_id: str | None = None):
        """The page. /chat/<id> is a deep link to one chat (the page reads the id from the URL)."""
        return FileResponse(WEB / "index.html")

    def dual(method: str, suffix: str):
        """Register a handler under /api/chats (the main path) AND /api/threads (the original name)."""
        def deco(fn):
            getattr(app, method)("/api/chats" + suffix)(fn)
            getattr(app, method)("/api/threads" + suffix, include_in_schema=False)(fn)       # the alias works but is not listed twice in /docs
            return fn
        return deco

    @app.get("/api/health")
    async def health():
        return {"llm": mode, "model": active_model(s, mode), "voice": bool(voice and voice.ready()), "voice_reason": (voice.not_ready_reason() if voice else "pipecat not installed (uv sync --extra voice)"),
                "kb_facts": len(kb.served()), "kb_version": kb.version, "crash_swept": swept}

    # ---- threads: a thread is one conversation; chat AND calls inside it share its history -------------------------------
    def _thread_json(user_id: str, tid: str) -> dict:
        t = store.require_thread(user_id, tid)
        row = next((x for x in store.list_threads(user_id, include_archived=True) if x["thread_id"] == tid), {})
        actor = hub.actors.get((user_id, tid))
        return {**row, "thread_id": t.thread_id, "title": t.title, "memory": t.memory, "archived": t.archived,
                "busy": bool(actor and actor.busy), "on_call": bool(actor and actor.call_hook is not None)}

    @dual("post", "")
    @_guard
    async def create_thread(body: dict):
        """Start a FRESH conversation: empty history. `memory: false` also reads no memories and writes none."""
        user_id = str(body.get("user_id") or "demo")
        tid = body.get("thread_id")
        if tid:                                           # the caller minted its own id: same rule as a message to an unknown thread
            store.ensure_thread(user_id, tid, memory=bool(body.get("memory", True)))
            store.set_active_thread(user_id, tid)
            store.set_lang(user_id, "", "", 0, "latin")
            store.clear_pending_confirm(user_id)
            if body.get("title"):
                store.rename_thread(user_id, tid, str(body["title"]))
        else:
            memory = bool(body.get("memory", True))
            reuse = store.empty_active_thread(user_id, memory) if body.get("reuse_empty") else None
            if reuse:                                     # "New chat" on a chat that is still empty: do not pile up blank chats
                return JSONResponse({**_thread_json(user_id, reuse), "reused": True}, status_code=200)
            tid = store.create_thread(user_id, str(body.get("title") or ""), memory=memory).thread_id
        return JSONResponse(_thread_json(user_id, tid), status_code=201)

    @app.get("/api/threads", include_in_schema=False)
    @_guard
    async def list_threads(user_id: str = "demo", include_archived: bool = False):
        store.active_thread(user_id)                      # a user always has at least one
        return store.list_threads(user_id, include_archived=include_archived)

    @app.get("/api/chats")
    @_guard
    async def list_chats(user_id: str = "demo", search: str | None = None, limit: int = Query(30, ge=1, le=100), page: int = Query(1, ge=1),
                         include_archived: bool = False):
        """The chat list, newest first: {data: [...], pagination: {limit, has_more, total_count}}.
        Blank chats are left out except the one you are on; `search` matches titles and message text."""
        store.active_thread(user_id)
        rows = store.list_threads(user_id, include_archived=include_archived, include_empty=False, search=(search or "").strip() or None)
        start = (page - 1) * limit
        return {"data": rows[start:start + limit], "pagination": {"limit": limit, "has_more": len(rows) > start + limit, "total_count": len(rows)}}

    @app.delete("/api/chats/{thread_id}")
    @app.delete("/api/threads/{thread_id}", include_in_schema=False)
    @_guard
    async def delete_chat(thread_id: str, user_id: str = "demo"):
        """Delete = archive: hidden from the list and from every prompt, kept for audit (a soft delete)."""
        store.require_thread(user_id, thread_id)
        actor = hub.actors.get((user_id, thread_id))
        if actor:
            await actor.stop()
        store.archive_thread(user_id, thread_id)
        return {"success": True, "thread_id": thread_id, "active": store.active_thread(user_id)}

    @dual("get", "/{thread_id}/messages/{message_id}")
    @_guard
    async def one_message(thread_id: str, message_id: str, user_id: str = "demo"):
        """One message with its parts and metadata (model, tokens, latency, language, guard result, voice...)."""
        store.require_thread(user_id, thread_id)
        ev = store.resolve_message(message_id, thread_id=thread_id)
        if not ev:
            raise MessageNotFound(message_id)
        return _event_json(ev)

    # ---- profile: who Sara is for this user (a woman or a man) ----------------------------------------------------------
    def _profile_json(user_id: str) -> dict:
        p = store.get_profile(user_id)
        voice = p.tts_voice or (s.tts_voice_male if p.persona_gender == "male" else s.tts_voice)
        return {"user_id": user_id, "persona_gender": p.persona_gender, "tts_voice": voice}

    @app.get("/api/profile")
    async def get_profile(user_id: str = "demo"):
        return _profile_json(user_id)

    @app.put("/api/profile")
    @app.patch("/api/profile")
    async def put_profile(body: dict):
        user_id = str(body.get("user_id") or "demo")
        g = body.get("persona_gender")
        if g is not None and str(g).lower() not in persona.GENDERS:
            return _err(400, "INVALID_GENDER", "persona_gender must be 'female' or 'male'.")
        store.set_profile(user_id, persona_gender=str(g).lower() if g is not None else None)
        return _profile_json(user_id)

    @dual("get", "/{thread_id}")
    @_guard
    async def get_thread(thread_id: str, user_id: str = "demo"):
        return _thread_json(user_id, thread_id)

    @dual("patch", "/{thread_id}")
    @_guard
    async def rename_thread(thread_id: str, body: dict):
        user_id = str(body.get("user_id") or "demo")
        store.require_thread(user_id, thread_id)
        store.rename_thread(user_id, thread_id, str(body.get("title") or ""))
        return _thread_json(user_id, thread_id)

    @dual("post", "/{thread_id}/activate")
    @_guard
    async def activate_thread(thread_id: str, body: dict):
        user_id = str(body.get("user_id") or "demo")
        store.set_active_thread(user_id, thread_id)
        return _thread_json(user_id, thread_id)

    @dual("post", "/{thread_id}/archive")
    @_guard
    async def archive_thread(thread_id: str, body: dict):
        user_id = str(body.get("user_id") or "demo")
        store.require_thread(user_id, thread_id)
        actor = hub.actors.get((user_id, thread_id))
        if actor:
            await actor.stop()
        store.archive_thread(user_id, thread_id)
        return {"thread_id": thread_id, "archived": True, "active": store.active_thread(user_id)}

    @dual("get", "/{thread_id}/messages")
    @_guard
    async def thread_messages(thread_id: str, user_id: str = "demo", upto: str | None = None):
        """The thread's visible messages. `upto=<message_id>` stops at that message (inclusive)."""
        store.require_thread(user_id, thread_id)
        cap = store.resolve_message(upto, thread_id=thread_id) if upto else None
        if upto and not cap:
            raise MessageNotFound(upto)
        evs = [e for e in store.events(user_id, include_redacted=False, thread_id=thread_id)
               if e.text and not e.archived and e.kind in ("msg", "utterance", "call_summary") and e.role in ("user", "sara", "system")
               and (cap is None or e.seq <= cap.seq)]
        return [_event_json(e) for e in evs]

    @dual("post", "/{thread_id}/messages")
    @_guard
    async def post_message(thread_id: str, body: dict):
        """Send a message into a thread. Idempotent with `client_message_id`: a retry returns the same message and triggers no second reply."""
        user_id = str(body.get("user_id") or "demo")
        text = str(body.get("text") or "").strip()
        if not text:
            return _err(400, "EMPTY_MESSAGE", "text is required.")
        actor = hub.get(user_id, thread_id)
        cid = str(body["client_message_id"]) if body.get("client_message_id") else None
        existed = bool(cid and store.find_client_event(actor.thread_id, cid))
        eid = await actor.submit(text, "chat", client_message_id=cid, source="api")
        ev = store.get_event(eid)
        return {"thread_id": actor.thread_id, "message_id": ev.message_id, "event_id": eid, "duplicate": existed}

    @dual("post", "/{thread_id}/messages/{message_id}/edit")
    @_guard
    async def edit_message(thread_id: str, message_id: str, body: dict):
        """Editing rewrites history: this message and everything after it are archived (kept for audit, never in a prompt again), then the
        new text is sent as a fresh message, so Sara answers with the history that came BEFORE the edited message."""
        user_id = str(body.get("user_id") or "demo")
        text = str(body.get("text") or "").strip()
        if not text:
            return _err(400, "EMPTY_MESSAGE", "text is required.")
        actor = hub.get(user_id, thread_id)
        ev = store.resolve_message(message_id, thread_id=thread_id)
        if not ev or ev.role != "user":
            raise MessageNotFound(message_id)             # only your own messages can be edited
        await actor.stop()                                # a reply to the old version must not land on the new history
        gone = store.archive_from(user_id, thread_id, message_id)
        eid = await actor.submit(text, "chat", client_message_id=str(body["client_message_id"]) if body.get("client_message_id") else None)
        return {"thread_id": thread_id, "archived": [store.get_event(i).message_id for i in gone],
                "message_id": store.get_event(eid).message_id, "event_id": eid}

    @dual("post", "/{thread_id}/stop")
    @_guard
    async def stop_thread(thread_id: str, body: dict):
        user_id = str(body.get("user_id") or "demo")
        store.require_thread(user_id, thread_id)
        actor = hub.actors.get((user_id, thread_id))
        return {"thread_id": thread_id, "stopped": bool(actor and await actor.stop())}

    @dual("get", "/{thread_id}/context")
    @_guard
    async def thread_context(thread_id: str, user_id: str = "demo", upto: str | None = None):
        """What the model would be shown for a turn at this point: this thread's history up to `upto`, plus the user's memories
        (none if the thread has memory off). It is the SAME read path a real turn uses (`Store.prompt_view`), not a re-implementation."""
        t = store.require_thread(user_id, thread_id)
        cap = store.resolve_message(upto, thread_id=thread_id) if upto else None
        if upto and not cap:
            raise MessageNotFound(upto)
        v = store.prompt_view(user_id, s.history_events, thread_id=thread_id, upto_event_id=cap.id if cap else None)
        return {"thread_id": thread_id, "upto": cap.message_id if cap else None, "memory_enabled": t.memory,
                "window": s.history_events,
                "memories": [{"key": m.key, "value": m.value} for m in v.memories],
                "messages": [{"message_id": e.message_id, "role": e.role, "channel": e.channel, "text": e.text} for e in v.events]}

    # ---- legacy / convenience: the ACTIVE thread -------------------------------------------------------------------
    @app.get("/api/history")
    @_guard
    async def history(user_id: str = "demo", thread_id: str | None = None):
        tid = store.ensure_thread(user_id, thread_id).thread_id
        evs = [e for e in store.events(user_id, include_redacted=False, thread_id=tid)
               if e.text and not e.archived and e.kind in ("msg", "utterance", "call_summary") and e.role in ("user", "sara", "system")]
        return [_event_json(e) for e in evs]

    @app.get("/api/memories")
    async def memories(user_id: str = "demo"):
        return [{"id": m.id, "key": m.key, "value": m.value, "channel": m.channel, "event_date": m.event_date}
                for m in store.active_memories(user_id)]

    @app.get("/api/traces")
    async def traces(channel: str | None = None, user_id: str | None = None):
        return [t for t in store.traces(channel) if user_id is None or t["user_id"] == user_id]

    @app.post("/api/chat")
    @_guard
    async def chat(body: dict):
        """REST door for the same actor (scripts, tests). `thread_id` optional (default: the active thread). The web UI uses the WebSocket."""
        actor = hub.get(body.get("user_id", "demo"), body.get("thread_id") or None)
        cid = str(body["client_message_id"]) if body.get("client_message_id") else None
        eid = await actor.submit(str(body["text"]), client_message_id=cid)
        ev = store.get_event(eid)
        return {"event_id": eid, "message_id": ev.message_id, "thread_id": actor.thread_id}

    @app.websocket("/ws")
    async def ws(sock: WebSocket, user_id: str = "demo", thread_id: str | None = None):
        await sock.accept()
        try:
            actor = hub.get(user_id, thread_id or None)
        except (ThreadAccessDenied, ValueError) as e:
            await sock.send_text(json.dumps({"type": "error", "code": "THREAD_ACCESS_DENIED" if isinstance(e, ThreadAccessDenied) else "INVALID_ID",
                                             "error": str(e)}))
            await sock.close(code=1008)
            return
        q: asyncio.Queue[dict] = asyncio.Queue()
        unsub = actor.subscribe(q.put_nowait)

        async def pump():
            while True:
                await sock.send_text(json.dumps(await q.get(), ensure_ascii=False))

        pump_task = asyncio.create_task(pump())
        try:
            await sock.send_text(json.dumps({"type": "hello", "user_id": user_id, "thread_id": actor.thread_id, "llm": mode,
                                             "busy": actor.busy, "on_call": actor.call_hook is not None}))
            while True:
                msg = json.loads(await sock.receive_text())
                if msg.get("type") == "message" and str(msg.get("text", "")).strip():
                    await actor.submit(str(msg["text"]).strip(), client_message_id=str(msg["client_message_id"]) if msg.get("client_message_id") else None, source="web")
                elif msg.get("type") == "typing":
                    actor.typing()
                elif msg.get("type") == "stop":
                    await actor.stop()
                elif msg.get("type") == "hangup" and voice:
                    voice.user_hung_up(user_id, actor.thread_id)
        except WebSocketDisconnect:
            pass
        finally:
            unsub()
            pump_task.cancel()

    if voice:
        voice.mount(app)
    return app


def app_factory() -> FastAPI:          # for `uvicorn sara.app:app_factory --factory`
    return create_app()
