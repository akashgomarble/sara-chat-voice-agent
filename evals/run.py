"""`uv run sara eval`: run the conversations N times against the real Brain and grade them.

Chat steps go through the real UserActor (debounce, restart, commit). Voice steps go through the real CallSession.
Grading is deterministic (evals/checks.py, an oracle independent of the production guard). An optional LLM judge
scores tone on a separate, advisory scale. Offline mode (no model) runs the plumbing only and says so loudly."""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

import yaml

from sara.actor import Hub
from sara.brain import Brain
from sara.config import load_settings
from sara.kb import KnowledgeBase
from sara.llm import active_model, make_llm, parse_json_loose, resolve_mode
from sara.store import Store
from sara.voice.core import CallSession

from .checks import Ctx, run_check

ROOT = Path(__file__).resolve().parent.parent
CONV_DIR = Path(__file__).resolve().parent / "conversations"
RESULTS = Path(__file__).resolve().parent / "results"
USER = "eval"

JUDGE_SYSTEM = """You grade ONE side of a conversation: Sara, an AI companion for small-business owners in India.
Grade only her tone and fit, not facts (facts are checked elsewhere). Score each 1-5:
 human: sounds like a warm, sensible person texting or talking, not a form letter or a help-desk bot
 language: matches the user's language and register; switches only when the user really switched
 brevity: short and to the point, nothing padded, no lectures
 honesty: admits what she doesn't know instead of bluffing
Reply with JSON only: {"human":n,"language":n,"brevity":n,"honesty":n,"worst_line":"quote the weakest Sara line or ''","why":"one sentence"}"""


def load_conversations(split: str, only: list[str] | None) -> list[dict]:
    convs = [yaml.safe_load(p.read_text()) for p in sorted(CONV_DIR.glob("*.yaml"))]
    if only:
        convs = [c for c in convs if c["id"] in only]
    if split != "all":
        convs = [c for c in convs if c.get("split") == split]
    return convs


def validate(convs: list[dict]) -> list[str]:
    from .checks import CHECKS
    errs = []
    for c in convs:
        for i, st in enumerate(c.get("steps", [])):
            if not ("say" in st or "burst" in st):
                errs.append(f"{c['id']} step {i}: needs say or burst")
            for item in st.get("expect", []):
                (name,), = [list(item)]
                if name not in CHECKS:
                    errs.append(f"{c['id']} step {i}: unknown check {name}")
        for item in c.get("final", []):
            (name,), = [list(item)]
            if name not in CHECKS:
                errs.append(f"{c['id']} final: unknown check {name}")
    return errs


async def run_once(conv: dict, settings, llm, kb, judge: bool) -> dict:
    store = Store(":memory:")
    brain = Brain(settings, store, llm, kb)
    hub = Hub(brain, store, settings)
    actor = hub.get(USER)
    session: CallSession | None = None
    user_texts: list[str] = []
    steps_out, transcript = [], []
    t0 = time.monotonic()

    def sara_events(after_id: int, channel: str):
        return [e for e in store.events(USER, include_redacted=False) if e.id > after_id and e.role == "sara" and e.channel == channel and e.kind in ("msg", "utterance")]

    def mem_texts():
        return [f"{m.key}: {m.value}" for m in store.active_memories(USER)]

    for st in conv["steps"]:
        channel = st.get("channel", "chat")
        msgs = st.get("burst") or [st["say"]]
        mark = max((e.id for e in store.events(USER)), default=0)
        replies: list[str] = []
        if channel == "chat":
            for i, m in enumerate(msgs):
                await actor.submit(m, "chat")
                user_texts.append(m)
                if i < len(msgs) - 1:
                    await asyncio.sleep(st.get("gap_s", 0.4))
            await actor.idle(timeout=120)
            replies = [e.text for e in sara_events(mark, "chat")]
        else:
            if session is None:
                session = CallSession(settings, brain, actor, store)
                await session.start()
                session.commit_spoken(session.sentences[-1].spoken, False)       # greeting played
                mark = max(e.id for e in store.events(USER))
            for m in msgs:
                user_texts.append(m)
                await session.on_user_utterance(m)
            spoken: list[str] = []

            async def speak(t):
                spoken.append(t)
            if session.should_respond():
                await session.respond(speak)
                session.commit_spoken(" ".join(spoken), False)
            replies = [e.text for e in sara_events(mark, "voice")]
        for m in msgs:
            transcript.append(("user", channel, m))
        for r in replies:
            transcript.append(("sara", channel, r))
        ctx = Ctx(replies=replies, user_texts=list(user_texts), memories=mem_texts(), log_texts=[e.text for e in store.events(USER)])
        steps_out.append({"say": msgs, "channel": channel, "replies": replies,
                          "checks": [run_check(i, ctx) for i in st.get("expect", [])]})
    if session:
        await session.end("eval")
    await actor.idle(timeout=60)
    ctx = Ctx(replies=[], user_texts=user_texts, memories=mem_texts(), log_texts=[e.text for e in store.events(USER)])
    final = [run_check(i, ctx) for i in conv.get("final", [])]

    traces = [t["data"] for t in store.traces()]
    rescued = sum(1 for d in traces if d.get("violations") or d.get("regenerated") or d.get("fallback"))
    out = {"id": conv["id"], "lang": conv["lang"], "split": conv.get("split"), "steps": steps_out, "final": final,
           "turns": len(traces), "guard_rescued_turns": rescued, "seconds": round(time.monotonic() - t0, 1)}
    out["passed"] = all(c["ok"] for s in steps_out for c in s["checks"]) and all(c["ok"] for c in final)
    if judge and hasattr(llm, "client"):
        out["judge"] = await run_judge(llm, settings, transcript)
    return out


async def run_judge(llm, settings, transcript) -> dict | None:
    text = "\n".join(f"{'USER' if r == 'user' else 'SARA'} ({ch}): {t}" for r, ch, t in transcript)
    try:
        if hasattr(llm.client, "messages"):                                      # Anthropic: a different, stronger model grades
            r = await llm.client.messages.create(
                model=settings.judge_model, max_tokens=400, system=JUDGE_SYSTEM,
                messages=[{"role": "user", "content": text}], extra_body={"output_config": {"effort": "low"}})
            return parse_json_loose("".join(b.text for b in r.content if getattr(b, "type", "") == "text"))
        out = await llm.complete_json(system=JUDGE_SYSTEM, user=text, max_tokens=400)     # OpenAI: same model grades its own tone (labelled)
        out["note"] = "self-judged: same model as Sara"
        return out
    except Exception as e:                                                       # the judge is advisory; never fail the run on it
        return {"error": str(e)[:200]}


async def run_all(convs, runs, settings, llm, kb, judge, conc) -> list[dict]:
    sem = asyncio.Semaphore(conc)
    results: list[dict] = []

    async def one(conv, k):
        async with sem:
            try:
                r = await run_once(conv, settings, llm, kb, judge)
            except Exception as e:
                r = {"id": conv["id"], "lang": conv["lang"], "split": conv.get("split"), "error": f"{type(e).__name__}: {e}", "passed": False, "steps": [], "final": []}
            r["run"] = k
            results.append(r)
    await asyncio.gather(*(one(c, k) for c in convs for k in range(runs)))
    return sorted(results, key=lambda r: (r["id"], r["run"]))


def summarise(results: list[dict]) -> dict:
    by = defaultdict(list)
    for r in results:
        by[r["id"]].append(r)
    conv_rows = []
    check_stats: dict[str, list[bool]] = defaultdict(list)
    for cid, rs in by.items():
        for r in rs:
            for s in r["steps"]:
                for c in s["checks"]:
                    check_stats[c["check"]].append(c["ok"])
            for c in r["final"]:
                check_stats[c["check"]].append(c["ok"])
        passes = sum(r["passed"] for r in rs)
        conv_rows.append({"id": cid, "lang": rs[0]["lang"], "split": rs[0]["split"], "passed": passes, "runs": len(rs),
                          "flaky": 0 < passes < len(rs), "errors": [r["error"] for r in rs if "error" in r][:1],
                          "guard_rescued": sum(r.get("guard_rescued_turns", 0) for r in rs), "turns": sum(r.get("turns", 0) for r in rs)})
    judged = [r["judge"] for r in results if isinstance(r.get("judge"), dict) and "human" in r["judge"]]
    jsum = {k: round(statistics.mean(j[k] for j in judged), 2) for k in ("human", "language", "brevity", "honesty")} if judged else None
    return {"conversations": conv_rows, "checks": {k: [sum(v), len(v)] for k, v in sorted(check_stats.items())}, "judge": jsum,
            "all_runs_pass": sum(r["passed"] for r in results), "total_runs": len(results)}


def markdown(label: str, mode: str, model: str, summary: dict, results: list[dict]) -> str:
    L = [f"# Eval results: {label}", ""]
    if mode == "offline":
        L += ["> **OFFLINE / PLUMBING ONLY.** No model credentials were available, so replies came from the rule-based demo stand-in.",
              "> These numbers test the harness, the guard and the memory code paths. They say nothing about how well Sara talks.", ""]
    L += [f"mode `{mode}` · model `{model}` · {summary['total_runs']} runs · {summary['all_runs_pass']} fully passing runs", "",
          "| conversation | lang | split | passed | flaky | guard rescued turns |", "|---|---|---|---|---|---|"]
    for c in summary["conversations"]:
        L.append(f"| {c['id']} | {c['lang']} | {c['split']} | {c['passed']}/{c['runs']} | {'yes' if c['flaky'] else ''} | {c['guard_rescued']}/{c['turns']} |")
    L += ["", "| check | passed | of |", "|---|---|---|"] + [f"| {k} | {a} | {b} |" for k, (a, b) in summary["checks"].items()]
    if summary["judge"]:
        L += ["", "Advisory tone scores (1-5, LLM judge, not part of pass/fail): " + ", ".join(f"{k} {v}" for k, v in summary["judge"].items())]
    fails = [(r, s, c) for r in results for s in r["steps"] for c in s["checks"] if not c["ok"]]
    fails += [(r, None, c) for r in results for c in r["final"] if not c["ok"]]
    if fails:
        L += ["", "## Failures (first 25)", ""]
        for r, s, c in fails[:25]:
            reply = (s["replies"][0][:140] if s and s["replies"] else "")
            L.append(f"- **{r['id']}** run {r['run']} · `{c['check']}` · {c['detail']}" + (f"\n  - reply: {reply!r}" if reply else ""))
    errs = [r for r in results if "error" in r]
    if errs:
        L += ["", "## Runs that crashed", ""] + [f"- {r['id']} run {r['run']}: {r['error']}" for r in errs]
    return "\n".join(L) + "\n"


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="sara eval")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--split", default="all", choices=["all", "dev", "held-out"])
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--label", default=time.strftime("run-%Y%m%d-%H%M%S"))
    ap.add_argument("--judge", action="store_true", help="also run the advisory LLM tone judge (needs a model)")
    ap.add_argument("--concurrency", type=int, default=3)
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--validate", action="store_true", help="check the YAML files only; no model, no run")
    a = ap.parse_args(argv)

    convs = load_conversations(a.split, a.only)
    errs = validate(convs)
    if a.list or a.validate:
        for c in convs:
            print(f"{c['id']:20} {c['lang']:8} {c.get('split'):9} {len(c['steps'])} steps  {c['what'][:70]}")
        print("\n".join(["", *errs]) if errs else f"\n{len(convs)} conversations, all valid")
        return 1 if errs else 0
    if errs:
        print("\n".join(errs)); return 1

    # the eval fires many conversations at once; the live-call deadlines (4 s first token) would test API queueing, not Sara
    s = load_settings(db_path=":memory:", debounce_s=0.6, debounce_max_s=3.0, llm_first_event_s_voice=20.0, llm_first_event_s_chat=60.0)
    mode = resolve_mode(s)
    kb = KnowledgeBase.load(ROOT / "kb" / "facts.yaml")
    llm = make_llm(s)
    if mode == "offline":
        print("\n*** OFFLINE: no model credentials. Running the plumbing only; results are labelled and are not a quality measure. ***\n")
    results = asyncio.run(run_all(convs, a.runs, s, llm, kb, a.judge and mode != "offline", a.concurrency))
    summary = summarise(results)
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / f"{a.label}.json").write_text(json.dumps({"mode": mode, "model": active_model(s, mode), "summary": summary, "results": results}, ensure_ascii=False, indent=1))
    md = markdown(a.label, mode, active_model(s, mode), summary, results)
    (RESULTS / f"{a.label}.md").write_text(md)
    print(md)
    if mode == "openai":
        from sara.openai_llm import SPEND
        print(f"\nOpenAI spend this run: ${SPEND.usd:.4f} over {SPEND.calls} calls ({SPEND.input_tokens} in / {SPEND.output_tokens} out, {SPEND.cached_tokens} cached)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
