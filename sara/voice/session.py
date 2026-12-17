"""VoiceService: the HTTP side of calling Sara. Mounts /api/offer (WebRTC signalling) on the same FastAPI app as chat,
so one process, one SQLite log, one brain. Everything else (the pipeline, the call logic) lives next to it."""
from __future__ import annotations

import logging
import os
import time

from fastapi import HTTPException, Request

from ..config import Settings
from ..store import ThreadAccessDenied

log = logging.getLogger("sara.voice")
RESUME_WINDOW_S = 30.0


def voice_readiness(s: Settings) -> tuple[bool, str]:
    """(ok, reason). Never raises: this feeds `sara doctor` and the 'Call' button's enabled state."""
    try:
        import pipecat  # noqa: F401
    except Exception:
        return False, "pipecat not installed: run `uv sync --extra voice`"
    need = []
    if s.stt == "sarvam" or s.tts == "sarvam":
        need.append("SARVAM_API_KEY")
    if s.stt == "deepgram":
        need.append("DEEPGRAM_API_KEY")
    if s.tts == "elevenlabs":
        need.append("ELEVENLABS_API_KEY")
    missing = [k for k in need if not os.environ.get(k)]
    if missing:
        return False, "missing " + ", ".join(missing) + " in .env (chat works without it)"
    return True, "ok"


class VoiceService:
    def __init__(self, s: Settings, brain, hub, store):
        self.s, self.brain, self.hub, self.store = s, brain, hub, store
        self._ok, self._reason = voice_readiness(s)
        self._handler = None
        self._tasks: set = set()
        self.last_end: dict[str, tuple[str, float]] = {}     # user_id -> (call_id, ended_at) for resume-after-drop
        self._hung_up: set[str] = set()                      # users who pressed Hang up: a drop and a hang-up look identical to WebRTC

    @staticmethod
    def _key(user_id: str, thread_id: str | None) -> str:
        return f"{user_id}|{thread_id or ''}"                # a dropped call resumes only inside the SAME thread

    def user_hung_up(self, user_id: str, thread_id: str | None = None) -> None:
        """The browser says the person ended the call on purpose, so calling back is a new call, not 'sorry, we got cut off'."""
        k = self._key(user_id, thread_id)
        self.last_end.pop(k, None)
        self._hung_up.add(k)

    def note_end(self, user_id: str, call_id: str, now: float | None = None, thread_id: str | None = None) -> None:
        k = self._key(user_id, thread_id)
        if k in self._hung_up:
            self._hung_up.discard(k)
            return
        self.last_end[k] = (call_id, now if now is not None else time.time())

    def resumable(self, user_id: str, now: float | None = None, thread_id: str | None = None) -> str | None:
        prev = self.last_end.get(self._key(user_id, thread_id))
        ok = bool(prev and (now if now is not None else time.time()) - prev[1] <= RESUME_WINDOW_S)
        return prev[0] if ok else None

    def ready(self) -> bool:
        return self._ok

    def not_ready_reason(self) -> str:
        return "" if self._ok else self._reason

    # ------------------------------------------------------------------------------------------
    def mount(self, app) -> None:
        @app.post("/api/offer")
        async def offer(request: Request):
            if not self._ok:
                raise HTTPException(503, f"voice unavailable: {self._reason}")
            return await self._offer(await request.json())

        @app.patch("/api/offer")
        async def patch(request: Request):
            if not self._ok:
                raise HTTPException(503, self._reason)
            from pipecat.transports.smallwebrtc.request_handler import IceCandidate, SmallWebRTCPatchRequest
            body = await request.json()
            cands = [IceCandidate(candidate=c["candidate"], sdp_mid=c.get("sdp_mid") or c.get("sdpMid"),
                                  sdp_mline_index=c.get("sdp_mline_index", c.get("sdpMLineIndex", 0))) for c in body.get("candidates", [])]
            await self._get_handler().handle_patch_request(SmallWebRTCPatchRequest(pc_id=body["pc_id"], candidates=cands))
            return {"status": "success"}

    def _get_handler(self):
        if self._handler is None:
            from pipecat.transports.smallwebrtc.request_handler import SmallWebRTCRequestHandler
            self._handler = SmallWebRTCRequestHandler()
        return self._handler

    async def _offer(self, body: dict) -> dict:
        import asyncio

        from pipecat.transports.smallwebrtc.request_handler import SmallWebRTCRequest

        from .core import CallSession
        from .pipeline import run_call

        data = body.get("request_data") or body.get("requestData") or {}
        user_id = str(data.get("user_id") or "demo")
        try:
            actor = self.hub.get(user_id, data.get("thread_id") or None)       # a call inside the named thread, else the active one
        except ThreadAccessDenied:
            raise HTTPException(403, {"error": "That thread is not yours.", "code": "THREAD_ACCESS_DENIED"})
        except ValueError as e:
            raise HTTPException(400, {"error": str(e), "code": "INVALID_ID"})
        thread_id = actor.thread_id
        prev_call = self.resumable(user_id, thread_id=thread_id)
        resumed = prev_call is not None
        session = CallSession(self.s, self.brain, actor, self.store, call_id=prev_call, resumed=resumed)

        async def on_connection(conn):
            async def finished(sess):
                self.note_end(user_id, sess.call_id, thread_id=thread_id)
            t = asyncio.create_task(run_call(self.s, session, conn, finished))
            self._tasks.add(t)
            t.add_done_callback(self._tasks.discard)

        req = SmallWebRTCRequest(sdp=body["sdp"], type=body.get("type", "offer"), pc_id=body.get("pc_id"),
                                 restart_pc=body.get("restart_pc"), request_data=data)
        answer = await self._get_handler().handle_web_request(req, on_connection)
        return {**answer, "call_id": session.call_id, "resumed": resumed, "thread_id": thread_id}

    async def close(self) -> None:
        for t in list(self._tasks):
            t.cancel()
        if self._handler:
            await self._handler.close()
