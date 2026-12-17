"""What is saved with every message, and how it is shown over the API.

Shaped like a typical production chat-message document: each message has `content` (the text), `parts` (typed pieces: text, tool calls)
and `metadata` (what produced it and what surrounds it). Nothing here changes behaviour: it only records what already happened.

USER message metadata    input (text|voice), channel, source, call_id, [stt model/mode], answered_by (the reply's message id), turn_id
ASSISTANT message meta   turn_id, channel, model + provider, usage (tokens), latency_ms (prompt / first token / first sentence / total),
                         stages (voice: silence -> model -> first audio), language, persona (gender, voice), tools, guard result
                         (violations, regenerated, fallback, degraded, faults), covers_message_ids, interrupted + planned text (voice)
ASSISTANT parts          [{type: tool-call, ...}, {type: text, text}]
"""
from __future__ import annotations

from .store import Event

_LAT = ("prompt_ms", "first_token_ms", "first_sentence_ms", "total_ms")


def user_meta(channel: str, *, source: str | None = None, call_id: str | None = None, stt: dict | None = None) -> dict:
    m: dict = {"input": "voice" if channel == "voice" else "text", "channel": channel}
    if source:
        m["source"] = source
    if call_id:
        m["call_id"] = call_id
    if stt:
        m["stt"] = stt
    return m


def _model_of(trace: dict) -> dict:
    rounds = trace.get("llm_rounds") or []
    last = rounds[-1] if rounds else {}
    out = {k: last[k] for k in ("backend_label", "attempts", "hedged", "fallback_used", "first_event_ms") if k in last}
    if trace.get("model"):
        out = {"model": trace["model"], **out}
    return out


def assistant_meta(res, *, channel: str, turn_id: str, covers: list[str], gender: str, call_id: str | None = None,
                   tts: dict | None = None, planned: str | None = None, interrupted: bool = False, stages: dict | None = None) -> dict:
    tr = res.trace or {}
    m: dict = {
        "turn_id": turn_id, "channel": channel,
        "llm": _model_of(tr),
        "usage": tr.get("usage") or None,
        "latency_ms": {k: round(tr[k]) for k in _LAT if k in tr},
        "language": {"lang": tr.get("lang"), "script": tr.get("script")},
        "persona": {"gender": gender, **({"voice": tts.get("voice")} if tts else {})},
        "guard": {"violations": list(res.violations), "regenerated": res.regenerated, "fallback": res.fallback,
                  "degraded": res.degraded, "faults": list(res.faults), "stop_reason": res.stop_reason or None},
        "tools": [{"name": t["name"], "ms": round(t.get("ms", 0))} for t in res.tool_calls],
        "covers_message_ids": covers, "kb_version": tr.get("kb_version"),
    }
    if call_id:
        m["call_id"] = call_id
    if stages:
        m["stages_ms"] = stages
    if tts:
        m["tts"] = tts
    if channel == "voice":
        m["interrupted"] = interrupted
        if planned and planned.strip():
            m["planned_text"] = planned
    return {k: v for k, v in m.items() if v not in (None, {}, [])}


def assistant_parts(res, text: str) -> list[dict]:
    parts: list[dict] = []
    for t in res.tool_calls:
        parts.append({"type": "tool-call", "toolName": t["name"], "input": t.get("input"),
                      "output": t.get("output"), "state": "error" if (t.get("output") or {}).get("error") else "result"})
    parts.append({"type": "text", "text": text})
    return parts


def message_json(e: Event) -> dict:
    """One message as the API returns it (every route uses this)."""
    parts = e.parts or ([{"type": "text", "text": e.text}] if e.text else [])
    return {"id": e.id, "message_id": e.message_id, "thread_id": e.thread_id, "seq": e.seq, "role": e.role, "channel": e.channel,
            "kind": e.kind, "text": e.text, "parts": parts, "metadata": e.meta or {}, "ts": e.ts,
            "created_at": e.ts, "updated_at": e.updated_at or e.ts, "interrupted": e.interrupted, "deleted": e.archived}
