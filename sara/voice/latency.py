"""Latency report for calls, from the turn_traces the call session writes. No estimates: only measured turns."""
from __future__ import annotations

import statistics
from collections import defaultdict

from ..store import Store

STAGES = [
    ("end_of_turn_ms", "caller stops talking -> turn confirmed (VAD + Smart Turn)"),
    ("brain_first_sentence_ms", "turn confirmed -> first sentence ready (prompt + LLM first token + 1st sentence)"),
    ("tts_first_audio_ms", "first sentence handed to TTS -> first audio out"),
    ("user_stop_to_audio_ms", "TOTAL: caller stops talking -> Sara's first audio (server side)"),
]


def pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    if not xs:
        return float("nan")
    k = (len(xs) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def summarise(traces: list[dict]) -> dict:
    groups: dict[str, dict[str, list[float]]] = {"all": defaultdict(list), "no_tool": defaultdict(list), "tool": defaultdict(list)}
    for t in traces:
        d = t["data"]
        stages = d.get("stages", {})
        g = "tool" if d.get("tools") else "no_tool"
        for k, v in stages.items():
            groups["all"][k].append(v)
            groups[g][k].append(v)
        for k in ("first_token_ms", "prompt_ms"):
            if k in d:
                groups["all"][k].append(d[k]); groups[g][k].append(d[k])
    return groups


def resilience(traces: list[dict]) -> dict:
    """How often the model layer misbehaved and how often the user still got an answer.
    A turn with a fault is 'recovered' unless it ended on a recovery/error line (`degraded`)."""
    faulty = [t for t in traces if t["data"].get("faults")]
    degraded = [t for t in faulty if t["data"].get("degraded")]
    kinds: dict[str, int] = defaultdict(int)
    for t in faulty:
        for f in set(t["data"]["faults"]):
            kinds[f] += 1
    return {"turns": len(traces), "with_fault": len(faulty), "degraded": len(degraded),
            "recovered": len(faulty) - len(degraded), "kinds": dict(sorted(kinds.items(), key=lambda kv: -kv[1]))}


def interruptions(events: list[dict]) -> dict:
    det = [e["data"]["interruption"]["detect_ms"] for e in events if "detect_ms" in e["data"].get("interruption", {})]
    stop = [e["data"]["interruption"]["stop_ms"] for e in events if "stop_ms" in e["data"].get("interruption", {})]
    return {"n": len(events), "detect_ms": det, "stop_ms": stop}


def report(db_path: str) -> str:
    store = Store(db_path)
    traces = store.traces("voice")
    if not traces:
        return "No voice turns recorded yet. Make a call, then run this again."
    groups = summarise(traces)
    lines = [f"Voice latency report: {len(traces)} turns ({sum(1 for t in traces if t['data'].get('interrupted'))} interrupted)\n"]
    for name in ("no_tool", "tool"):
        g = groups[name]
        n = len(g.get("user_stop_to_audio_ms", []))
        lines.append(f"[{name.replace('_', '-')} turns] n={n}")
        lines.append(f"  {'stage':58} {'p50':>8} {'p90':>8} {'max':>8}")
        for key, label in STAGES + [("first_token_ms", "   LLM time to first token (inside the brain stage)"), ("prompt_ms", "   prompt build + DB read")]:
            xs = g.get(key, [])
            if xs:
                lines.append(f"  {label:58} {pct(xs, .5):8.0f} {pct(xs, .9):8.0f} {max(xs):8.0f}")
        lines.append("")
    tot = groups["no_tool"].get("user_stop_to_audio_ms", [])
    if tot:
        verdict = "within" if pct(tot, .5) <= 1200 and pct(tot, .9) <= 2000 else "OUTSIDE"
        lines.append(f"Target: p50 <= 1200 ms and p90 <= 2000 ms (non-tool turns). Measured p50 {pct(tot, .5):.0f} / p90 {pct(tot, .9):.0f}: {verdict} target.")
    ev = interruptions(store.traces("voice_event"))
    if ev["n"]:
        lines.append(f"[barge-in] n={ev['n']}   (detect = caller starts speaking -> interruption fires; stop = interruption -> Sara's audio stops)")
        for label, xs in (("detect", ev["detect_ms"]), ("stop", ev["stop_ms"])):
            if xs:
                lines.append(f"  {label:58} {pct(xs, .5):8.0f} {pct(xs, .9):8.0f} {max(xs):8.0f}")
        lines.append("")
    r = resilience(traces + store.traces("chat"))
    if r["turns"]:
        lines.append(f"[model reliability] {r['turns']} turns (voice + chat): {r['with_fault']} had a model fault, {r['recovered']} recovered, "
                     f"{r['degraded']} ended on a recovery line" + (f"   kinds: {r['kinds']}" if r["kinds"] else ""))
        lines.append("")
    lines.append("All values are ms, measured on the server between pipeline events. Network + browser playout are not included.")
    return "\n".join(lines)
