"""`uv run sara` -> serve.  `sara doctor` | `sara chat` | `sara eval` | `sara latency-report`."""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import date

from .config import load_settings


def _quiet_logs() -> None:
    """The default Pipecat log is hundreds of DEBUG lines a second. Show what matters (what was heard, what she said, problems);
    `SARA_LOG=debug` brings everything back."""
    import logging
    import warnings
    level = os.environ.get("SARA_LOG", "INFO").upper()
    warnings.filterwarnings("ignore", category=DeprecationWarning)
    noisy = ("Data channel not established", "Data channel not ready")        # RTVI app messages we do not use
    try:
        from loguru import logger
        logger.remove()
        logger.add(sys.stderr, level=level, filter=lambda r: not any(n in r["message"] for n in noisy),
                   format="<dim>{time:HH:mm:ss}</dim> {level: <7} {message}")
    except ImportError:
        pass
    h = logging.StreamHandler(sys.stderr)
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S"))
    sara_log = logging.getLogger("sara")
    sara_log.addHandler(h)
    sara_log.setLevel(getattr(logging, level, logging.INFO))
    sara_log.propagate = False


def cmd_serve(a) -> None:
    import uvicorn
    s = load_settings()
    _quiet_logs()
    print(f"\n  Sara is starting on http://{s.host}:{s.port}\n")
    uvicorn.run("sara.app:app_factory", factory=True, host=s.host, port=s.port, log_level="warning")


def cmd_doctor(a) -> None:
    from .kb import KnowledgeBase
    from .llm import have_credentials, resolve_mode
    s = load_settings()
    ok = lambda b: "ok " if b else "-- "
    print("Sara doctor\n")
    print(f"{ok(sys.version_info >= (3, 11))}python {sys.version.split()[0]}")
    mode = resolve_mode(s)
    from .llm import active_model, make_llm
    real = mode in ("anthropic", "openai")
    print(f"{ok(real)}LLM mode: {mode}" + (f" ({active_model(s, mode)})" if real else "   (no model credentials: demo mode. Set OPENAI_API_KEY or ANTHROPIC_API_KEY / `ant auth login`)"))
    if real and a.live:
        async def ping():
            llm = make_llm(s)
            out = []
            async for ev in llm.stream(system=["Reply with one word."], messages=[{"role": "user", "content": "Say hi"}], tools=[], max_tokens=50):
                if ev.kind == "text":
                    out.append(ev.text)
            return "".join(out)
        try:
            print(f"ok live call to {active_model(s, mode)}: {asyncio.run(ping()).strip()!r}")
        except Exception as e:
            print(f"-- live call failed: {type(e).__name__}: {str(e)[:200]}")
    kb = KnowledgeBase.load(s.kb_path)
    print(f"ok KB: {len(kb.served())} served facts, {len(kb.unverified)} topics deliberately not claimed (version {kb.version})")
    od = kb.overdue(date.today())
    print(f"{ok(not od)}KB freshness: " + ("all review dates in the future" if not od else "OVERDUE, re-verify: " + ", ".join(f.id for f in od)))
    nh = kb.needs_human_check()
    print(f"{ok(not nh)}human verification: {len(kb.served()) - len(nh)}/{len(kb.served())} served facts opened on their source page by a person"
          + ("" if not nh else "  (set human_verified_on in kb/facts.yaml as you check each)"))
    for k in ("SARVAM_API_KEY", "DEEPGRAM_API_KEY", "ELEVENLABS_API_KEY"):
        print(f"{ok(bool(os.environ.get(k)))}{k} {'set' if os.environ.get(k) else 'not set'}")
    try:
        import pipecat  # noqa
        print("ok voice dependencies installed (pipecat)")
    except Exception:
        print("-- voice dependencies not installed:  uv sync --extra voice   (chat works without them)")
    from .voice.session import voice_readiness
    print(voice_readiness(s))
    if a.live and os.environ.get("SARVAM_API_KEY"):
        from .voice.check import sarvam_live_check
        for good, msg in asyncio.run(sarvam_live_check(os.environ["SARVAM_API_KEY"])):
            print(f"{ok(good)}Sarvam live: {msg}")


def cmd_chat(a) -> None:
    """Terminal chat against the same brain (handy for quick checks)."""
    from .actor import Hub
    from .brain import Brain
    from .kb import KnowledgeBase
    from .llm import make_llm
    from .store import Store
    s = load_settings()
    store, kb = Store(s.db_path), KnowledgeBase.load(s.kb_path)
    brain = Brain(s, store, make_llm(s), kb)
    if a.list:
        for t in store.list_threads(a.user):
            print(f"{'*' if t['active'] else ' '} {t['thread_id']}  {t['messages']:>3} msgs  {'(no memory) ' if not t['memory'] else ''}{t['title'] or '(empty)'}")
        return
    if a.new or a.private:
        thread = store.create_thread(a.user, memory=not a.private)          # a FRESH conversation: no history (a.private: no memories either)
        print(f"(new thread {thread.thread_id}{', memory off' if a.private else ''})")
    else:
        thread = store.ensure_thread(a.user, a.thread)
    actor = Hub(brain, store, s).get(a.user, thread.thread_id)

    async def run():
        def show(m):
            if m["type"] == "sara":
                print(f"Sara [{m['message_id']}]:", " ".join(m["bubbles"]))
        actor.subscribe(show)
        print(f"(user={a.user} thread={actor.thread_id}, ctrl-d to quit)")
        loop = asyncio.get_running_loop()
        while True:
            try:
                line = await loop.run_in_executor(None, input, "you: ")
            except EOFError:
                break
            if line.strip():
                await actor.submit(line)
                await actor.idle()
    asyncio.run(run())


def cmd_eval(a) -> None:
    from evals.run import main as eval_main
    raise SystemExit(eval_main(a.rest))


def cmd_latency(a) -> None:
    from .voice.latency import report
    print(report(load_settings().db_path))


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "eval":              # the eval runner owns its flags
        from evals.run import main as eval_main
        raise SystemExit(eval_main(sys.argv[2:]))
    p = argparse.ArgumentParser(prog="sara")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("serve")
    d = sub.add_parser("doctor"); d.add_argument("--live", action="store_true", help="make one tiny real LLM call")
    c = sub.add_parser("chat"); c.add_argument("--user", default="demo")   # the same person as the web page
    c.add_argument("--thread", help="continue this thread (default: the user's active one)")
    c.add_argument("--new", action="store_true", help="start a fresh thread (empty history; what Sara knows is kept)")
    c.add_argument("--private", action="store_true", help="start a fresh thread with memory OFF (reads no memories, writes none)")
    c.add_argument("--list", action="store_true", help="list the user's threads and exit")
    sub.add_parser("eval", help="run the conversation evals (flags: --runs --split --only --judge --validate --list)")
    sub.add_parser("latency-report")
    a = p.parse_args()
    {"serve": cmd_serve, "doctor": cmd_doctor, "chat": cmd_chat, "eval": cmd_eval, "latency-report": cmd_latency, None: cmd_serve}[a.cmd](a)


if __name__ == "__main__":
    main()
