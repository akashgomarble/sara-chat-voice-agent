"""`sara doctor --live` for the speech stack: proves the key, the credits and the TLS trust for the websocket path,
and says which of those is wrong. (A bad key and an empty account look identical to a caller: silence.)"""
from __future__ import annotations

import asyncio
import os
import time

import httpx

from ..config import ensure_ca_bundle

REST_STATUS = {
    200: (True, "key accepted, credits available"),
    402: (False, "out of Sarvam credits (402): top up, then retry"),
    403: (False, "Sarvam rejected the key (403 invalid_api_key_error): re-copy it from the dashboard; check l/1/I look-alikes"),
    429: (False, "rate limited (429): wait a minute"),
}


def _rest_tts(key: str) -> tuple[bool, str]:
    t = time.time()
    try:
        r = httpx.post("https://api.sarvam.ai/text-to-speech", headers={"api-subscription-key": key}, timeout=20,
                       json={"text": "Namaste", "target_language_code": "hi-IN", "speaker": "priya", "model": "bulbul:v3"})
    except Exception as e:
        return False, f"cannot reach api.sarvam.ai: {e!r}"
    ok, msg = REST_STATUS.get(r.status_code, (False, f"unexpected HTTP {r.status_code}: {r.text[:120]}"))
    return ok, f"{msg} ({(time.time() - t) * 1000:.0f} ms)"


async def _ws(url: str, key: str) -> tuple[bool, str]:
    import websockets
    t = time.time()
    hdr = {"Api-Subscription-Key": key}
    try:
        try:
            conn = websockets.connect(url, additional_headers=hdr, open_timeout=10)
        except TypeError:                                   # older websockets
            conn = websockets.connect(url, extra_headers=hdr, open_timeout=10)
        async with conn:
            return True, f"opened ({(time.time() - t) * 1000:.0f} ms)"
    except Exception as e:
        return False, f"{type(e).__name__}: {str(e)[:140]}"


async def sarvam_live_check(key: str) -> list[tuple[bool, str]]:
    out = [(True, f"TLS trust: {ensure_ca_bundle()}")]
    out.append(await asyncio.to_thread(_rest_tts, key))
    for name, url in (("STT websocket", "wss://api.sarvam.ai/speech-to-text-realtime/ws?language_code=hi-IN&model=saaras:v4&sample_rate=16000"),
                      ("TTS websocket", "wss://api.sarvam.ai/text-to-speech/ws?model=bulbul:v3")):
        ok, msg = await _ws(url, key)
        out.append((ok, f"{name}: {msg}"))
    return out
