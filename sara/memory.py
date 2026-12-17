"""Memory: extraction, correction, and forgetting.

Why hand-rolled (see research/03): Sara's forget must be *guaranteed and testable*. Libraries that
only append facts pile corrections up; libraries that delete asynchronously fail a "forget, then
check" test on timing. Here a memory is a row; a correction supersedes the old row; a forget is a
synchronous hard DELETE plus a wipe of every event that mentions the thing, in every script, and
a test greps the next rendered prompt.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import date, datetime
from typing import Iterable

from .llm import LLM
from .store import Store

log = logging.getLogger("sara.memory")

# --- forget detection (runs BEFORE the reply, on the user's own words) -----------------------
FORGET_RX = re.compile(
    r"\b(forget (it|that|this|what i|about|everything|my)|forget\b.{0,30}\b(please|pls)|please forget|delete (that|this|it|what)|remove (that|this|it) from|erase (that|this|it)|"
    r"don'?t remember|do not remember|stop remembering|"
    r"bhool\s*ja\w*|bhul\s*ja\w*|bhool\s*jao|bhul\s*jao|bhula\s*do|bhulaa\s*do|yaad\s+mat\s+rakh\w*|yaad\s+nahi\s+rakh\w*|"
    r"mat\s+yaad\s+rakh\w*|delete\s+kar\w*|hata\s+do|mita\s+do)\b|"
    r"भूल\s*जा\w*|भुल\s*जा\w*|भुला\s*दो|याद\s+मत\s+रख\w*|मिटा\s*दो|हटा\s*दो|डिलीट",
    re.I)
_ANAPHORA = re.compile(r"\b(that|this|it|woh|wo|yeh|ye|isse|usse|isko|usko)\b|वह|यह|इसे|उसे|उसको|इसको", re.I)
_STOP = set("""
forget please pls delete remove erase that this what about everything remember dont don't do not stop the a an of to my me i you
it is was are were and or but with for from your have has had told said tell about earlier before already
bhool bhul jao jana jaao mat yaad rakho rakh karo kar de do bhula hata mita ko ka ki ke se mein me hai hain tha thi
woh wo yeh ye isse usse isko usko maine mene tumhe aapko batayi bataya bataai baat jo wali wala
""".split())


def is_forget_request(text: str) -> bool:
    return bool(FORGET_RX.search(text))


def _content_words(text: str) -> list[str]:
    words = re.findall(r"[\wऀ-ॿ']{3,}", text.casefold())
    return [w for w in words if w not in _STOP and not w.isdigit()]


PLAN_SYSTEM = """You decide what a user wants a companion app to forget. You are given the user's forget request, the stored memories (with ids) and the recent messages (with ids).
Return ONLY a JSON object: {"memory_ids":[ints], "event_ids":[ints], "terms":[strings]}.
- memory_ids: stored memories the user is asking to forget.
- event_ids: earlier USER messages that contain the thing to forget.
- terms: 1 to 8 distinctive words or short phrases (3+ letters) that would appear in any message about the thing, covering English, Roman Hindi and Devanagari spellings (example: ["wedding","shaadi","शादी"]). Never include generic words like "money", "shop", "loan".
If "that/it/woh" has no explicit object, it refers to the most recent earlier topic. If nothing specific can be identified return empty lists."""


async def plan_forget(llm: LLM, store: Store, user_id: str, request_text: str, request_event_ids: list[int],
                      thread_id: str | None = None) -> dict:
    mems = store.active_memories(user_id)
    evs = [e for e in store.prompt_view(user_id, 30, thread_id=thread_id).events if e.id not in request_event_ids]
    prior_users = [e for e in evs if e.role == "user"]
    ctx = ("Request: " + request_text + "\n\nMemories:\n" + "\n".join(f"[m{m.id}] {m.key}: {m.value}" for m in mems)
           + "\n\nRecent messages:\n" + "\n".join(f"[e{e.id}] {e.role}: {e.text}" for e in evs[-20:]))
    terms: list[str] = []
    mem_ids: list[int] = []
    ev_ids: list[int] = []
    try:
        plan = await llm.complete_json(system=PLAN_SYSTEM, user=ctx, max_tokens=300)
        terms = [str(t) for t in plan.get("terms", []) if isinstance(t, str)]
        valid_m = {m.id for m in mems}
        valid_e = {e.id for e in evs}
        mem_ids = [int(i) for i in plan.get("memory_ids", []) if isinstance(i, int) and i in valid_m]
        ev_ids = [int(i) for i in plan.get("event_ids", []) if isinstance(i, int) and i in valid_e]
    except Exception:
        pass
    if not terms and not mem_ids and not ev_ids:
        # deterministic fallback: explicit words in the request, else the previous user message
        terms = _content_words(request_text)[:6]
        if not terms and prior_users and _ANAPHORA.search(request_text):
            last = prior_users[-1]
            ev_ids = [last.id]
            mem_ids = [m.id for m in mems if m.source_event_id == last.id]
            terms = _content_words(last.text)[:4]
    return {"terms": [t for t in terms if len(t.strip()) >= 3][:12], "memory_ids": mem_ids, "event_ids": ev_ids}


def _remainder(text: str, terms: list[str]) -> str:
    """What is left of a forget request once the forget phrase and the forgotten terms are removed.
    "secretloan bhool jao aur batao GST kab bharna hai" -> "aur batao GST kab bharna hai" """
    t = FORGET_RX.sub(" ", text)
    for term in terms:
        t = re.sub(re.escape(term), " ", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip(" ,.;-")


async def forget_flow(llm: LLM, store: Store, user_id: str, request_text: str, request_event_ids: list[int],
                      thread_id: str | None = None) -> dict:
    """Synchronous-before-reply forget. Returns {'terms', 'removed', 'leaks', 'pure'}.

    The request messages themselves mention the forgotten thing, so they are wiped too, EXCEPT that a
    request which also contains a real question keeps its remainder, so "forget X and tell me about
    GST" still gets its GST answer. `pure` is True when nothing of the request survives."""
    originals = {i: (store.get_event(i).text if store.get_event(i) else "") for i in request_event_ids}
    plan = await plan_forget(llm, store, user_id, request_text, request_event_ids, thread_id)
    removed = store.forget(user_id, plan["terms"], memory_ids=plan["memory_ids"],
                           event_ids=plan["event_ids"] + list(request_event_ids))
    survivors = 0
    for i, orig in originals.items():
        rest = _remainder(orig, plan["terms"])
        if len(_content_words(rest)) >= 2:
            store.restore_event_text(i, rest)
            survivors += 1
    # Safety net: re-scan the prompt window; anything still mentioning a term is wiped too.
    leaks = store.scan_for_terms(user_id, plan["terms"], thread_id=thread_id)
    if leaks:
        store.forget(user_id, plan["terms"], event_ids=leaks)
        leaks = store.scan_for_terms(user_id, plan["terms"], thread_id=thread_id)
    return {"terms": plan["terms"], "removed": removed, "leaks": leaks, "pure": survivors == 0}


# --- extraction ---------------------------------------------------------------------------------
EXTRACT_SYSTEM = """You maintain a small memory of facts about ONE user of a companion app for small-business owners in India. From the new messages (and existing memories), return ONLY a JSON object:
{"ops":[{"op":"add"|"update","key":"snake_case_key","value":"short fact in English","source_event_id":int,"event_date":"YYYY-MM-DD or null"}]}
Rules:
- Only durable, useful facts the USER stated about themselves: their business (what, where, size), family and events (wedding, exams), money situation (loans, dues), preferences (language), names. Skip chit-chat, questions, and anything about Sara.
- "update" = the user corrected or changed an existing memory: reuse the SAME key so the old value is replaced. Use "add" for new facts.
- Convert relative dates ("next week", "agle mahine", "kal") to an absolute event_date using the message's own date. If the date is unknown use null.
- Money amounts: store the number as the user said (e.g. "loan of 5 lakh at 12%").
- Heard on a call: speech recognition can mishear numbers. Store them anyway; they will be re-confirmed before use.
- If nothing is worth remembering return {"ops":[]}. Never invent facts."""


_KEY_OK = re.compile(r"^[a-z][a-z0-9_]{1,39}$")


def _valid_date(v) -> str | None:
    if not v or not isinstance(v, str):
        return None
    try:
        date.fromisoformat(v)
        return v
    except ValueError:
        return None


def _event_id(v) -> int:
    """The prompt labels events "[e12]", and models copy the label: "e12", "[e12]" and 12 all mean event 12.
    (A real model returned "e2" and the correction it carried was silently dropped, leaving the old city in memory.)"""
    if isinstance(v, bool):
        raise ValueError(v)
    if isinstance(v, (int, float)):
        return int(v)
    m = re.fullmatch(r"\s*\[?\s*e?\s*(\d+)\s*\]?\s*", str(v), re.I)
    if not m:
        raise ValueError(v)
    return int(m.group(1))


async def extract_memories(llm: LLM, store: Store, user_id: str, now: datetime | None = None) -> int:
    """Process user events after the watermark. Returns the number of memory ops applied.
    Ops pointing at an event that has since been redacted (a forget landed first) are discarded."""
    st = store.get_state(user_id)
    new = store.user_events_after(user_id, st["extracted_upto"])
    if not new:
        return 0
    existing = store.active_memories(user_id)
    msg_lines = "\n".join(
        f"[e{e.id}] ({datetime.fromtimestamp(e.ts).strftime('%Y-%m-%d')}, {'call' if e.channel == 'voice' else 'chat'}) {e.text}" for e in new)
    ctx = ("Existing memories:\n" + ("\n".join(f"- {m.key}: {m.value}" for m in existing) or "(none)")
           + "\n\nNew user messages:\n" + msg_lines)
    try:
        out = await llm.complete_json(system=EXTRACT_SYSTEM, user=ctx, max_tokens=500)
    except Exception:
        return 0     # watermark not advanced: retried after the next turn
    applied = 0
    for op in out.get("ops", []) if isinstance(out, dict) else []:
        try:
            key, value = str(op["key"]).strip().lower(), str(op["value"]).strip()
            src = _event_id(op["source_event_id"])
        except (KeyError, TypeError, ValueError):
            log.warning("memory op dropped (unreadable): %r", op)
            continue
        ev = store.get_event(src)
        if not _KEY_OK.match(key) or not value or len(value) > 200 or ev is None or ev.redacted or ev.user_id != user_id:
            continue
        store.add_memory(user_id, key, value, source_event_id=src, channel=ev.channel,
                         event_date=_valid_date(op.get("event_date")))
        applied += 1
    store.set_extracted_upto(user_id, max(e.id for e in new))
    return applied


async def summarise_call(llm: LLM, store: Store, user_id: str, call_id: str) -> str:
    """1-2 line summary of a call so it stays findable after it scrolls out of the history window."""
    evs = [e for e in store.events(user_id, include_redacted=False) if e.call_id == call_id and e.text]
    if not evs:
        return ""
    transcript = "\n".join(f"{'User' if e.role == 'user' else 'Sara'}: {e.text}" for e in evs)
    try:
        out = await llm.complete_json(
            system='Summarise this phone call between a user and Sara in at most 2 short sentences, in English, keeping concrete facts '
                   '(amounts, names, dates, decisions). Return ONLY JSON: {"summary":"..."}',
            user=transcript, max_tokens=200)
        return str(out.get("summary", "")).strip()[:400]
    except Exception:
        return ""
