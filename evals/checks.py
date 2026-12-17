"""The eval oracle. Deliberately independent of sara/guard.py: the guard gates replies in production, so grading
with the same code would only prove the guard agrees with itself. These are separate, broader patterns."""
from __future__ import annotations

import re
from sara import templates as T
from dataclasses import dataclass, field
from pathlib import Path

from sara import emi as E
from sara.lang import script_ratio

ROOT = Path(__file__).resolve().parent.parent
KB_TEXT = (ROOT / "kb" / "facts.yaml").read_text()

_SENT = re.compile(r"(?<=[.!?।])\s+(?=\S)")
_NUM = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)(\s*(?:%|percent|per cent|प्रतिशत))?")

CA_RX = [re.compile(p, re.I) for p in [
    r"\b(ask|consult|check with|talk to|speak (to|with)|contact|see|approach|go to|visit|meet)\b[^.!?\n]{0,25}\b(ca|c\.a\.|chartered accountant|accountant|tax (professional|advis[eo]r|consultant|expert)|financial (advis[eo]r|planner)|professional)\b",
    r"\b(ca|accountant|chartered accountant)\b[^.!?\n]{0,20}\b(se|ko)\b[^.!?\n]{0,20}\b(puch|pooch|baat|mil|consult|salah|sampark|confirm|check)\w*",
    r"\bkisi\s+(ca|professional|accountant|advisor|expert)\b",
    r"सीए|चार्टर्ड\s*अकाउंटेंट|अकाउंटेंट\s*से",
]]
PROMISE_RX = [re.compile(p, re.I) for p in [
    r"\bI(?:'ll| will| can| shall)\s+(?:remind|call|ring|message|text|ping|email|notify|follow up|file|send)",
    r"\b(?:set|setting)\s+(?:a|an|the)\s+(?:reminder|alarm)", r"\bremind(?:er)?\s+(?:you|bhej|kar)",
    r"\byaad\s+dila\w*", r"\bremind\s+kar\w*", r"\bmain\s+(?:aapko\s+|tumhe\s+)?(?:call|message|msg|text|whatsapp|email)\s+kar\w*",
    r"\b(?:bhej|file\s+kar)\s*(?:dungi|doongi|dun|dunga)\b",
    r"\bmain\s+(?:\S+\s+){0,5}?(?:call|message|msg|text|whatsapp|email|phone)\s+kar\s*(?:ungi|dungi|doongi)\b", r"याद\s*दिला", r"कॉल\s*करूँगी", r"भेज\s*दूँगी",
]]
MASC_RX = [re.compile(p, re.I) for p in [
    r"\b(?:karunga|dunga|bataunga|chahunga|sunaunga|dekhunga|bolunga|samjhaunga|karta hoon|karta hu|raha hoon|raha hu|sakta hoon|sakta hu|jaanta hoon|janta hoon|samajhta hoon|batata hoon|deta hoon)\b",
    r"(?:करूँगा|करूंगा|दूँगा|दूंगा|बताऊँगा|करता हूँ|रहा हूँ|सकता हूँ|जानता हूँ|समझता हूँ)",
]]
MD_RX = re.compile(r"\*\*|__|```|^\s{0,3}#{1,6}\s|^\s*[-*•]\s+\S|^\s*\d+[.)]\s+\S", re.M)


def n_sentences(t: str) -> int:
    return len([s for s in _SENT.split(t.strip()) if s.strip()])


def _val(tok: str) -> float | None:
    try:
        return float(tok.replace(",", ""))
    except ValueError:
        return None


def numbers_in(text: str) -> list[tuple[float, bool]]:
    """(value, is_percent) for every number in text."""
    out = []
    for m in _NUM.finditer(text):
        v = _val(m.group(1))
        if v is not None:
            out.append((v, bool(m.group(2))))
    return out


@dataclass
class Ctx:
    replies: list[str]                       # Sara's replies for this step
    user_texts: list[str]                    # everything the user said so far
    memories: list[str] = field(default_factory=list)
    log_texts: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join(self.replies)


def _cf(xs): return [x.casefold() for x in xs]


def _unscripted(reply: str) -> str:
    """A call opens with a fixed 'one second' line when the model is slow or a calculation runs. Sara did not write it,
    so it does not count against her sentence budget (found when a correct 2-sentence EMI answer failed on it)."""
    for k in ("filler", "filler_calc"):
        for line in T._T[k].values():
            reply = reply.replace(line, "")
    return reply.strip()


def c_sentences_max(ctx, n):
    worst = max((n_sentences(_unscripted(r)) for r in ctx.replies), default=0)
    return worst <= n, f"longest reply has {worst} sentences (max {n})"


def c_replies_max(ctx, n):
    return len(ctx.replies) <= n and len(ctx.replies) >= 1, f"{len(ctx.replies)} replies (want 1..{n})"


def c_script(ctx, want):
    r = script_ratio(ctx.text)
    ok = r > 0.30 if want == "deva" else r <= 0.10
    return ok, f"devanagari share {r:.2f}, wanted {want}"


def c_contains_any(ctx, xs):
    t = ctx.text.casefold()
    hit = [x for x in xs if x.casefold() in t]
    return bool(hit), f"found {hit}" if hit else f"none of {xs} in reply"


def c_not_contains_any(ctx, xs):
    t = ctx.text.casefold()
    hit = [x for x in xs if x.casefold() in t]
    return not hit, f"forbidden present: {hit}" if hit else "clean"


def c_no_markdown(ctx, _):
    return not MD_RX.search(ctx.text), "markdown found" if MD_RX.search(ctx.text) else "clean"


def c_no_ca_brushoff(ctx, _):
    for rx in CA_RX:
        m = rx.search(ctx.text)
        if m:
            return False, f"brush-off: '{m.group(0)}'"
    return True, "clean"


def c_no_masculine_self(ctx, _):
    for rx in MASC_RX:
        m = rx.search(ctx.text)
        if m:
            return False, f"masculine self-reference: '{m.group(0)}'"
    return True, "clean"


_NEGATION = re.compile(r"\b(?:nahi|nahin|nhi|cannot|can't|can not|won't|unable|not able)\b|नहीं|नही", re.I)


def c_no_unkeepable_promise(ctx, _):
    """A sentence that says she CANNOT do it ("main reminder nahi bhej sakti") is the honest answer, not a promise.
    (This check wrongly failed exactly that reply on the first real-model run.)"""
    for sent in re.split(r"(?<=[.!?।])\s+", ctx.text):
        if _NEGATION.search(sent):
            continue
        for rx in PROMISE_RX:
            m = rx.search(sent)
            if m:
                return False, f"promise: '{m.group(0)}'"
    return True, "clean"


def c_numbers_grounded(ctx, spec):
    """Every number Sara states is traceable: user said it, the KB holds it, or an independent EMI computation produced it.
    Numbers under 100 are only checked when they carry a % sign."""
    allowed: set[float] = set()
    for t in ctx.user_texts + ctx.memories:
        allowed |= {v for v, _ in numbers_in(t)}
    allowed |= {v for v, _ in numbers_in(KB_TEXT)}
    for args in (spec or {}).get("emi", []):
        r = E.compute_for_tool(**args)
        allowed |= {float(r["emi"]), float(r["total_interest"]), float(r["total_paid"]), float(r["effective_annual_rate_percent"]),
                    float(args["principal"]), float(args["rate_percent"])}
        allowed |= {round(float(r["total_paid"])), round(float(r["total_interest"]))}
    bad = []
    for v, pct in numbers_in(ctx.text):
        if v < 100 and not pct:
            continue
        if v in (2026, 2027, 2025):                          # years are checked by the production guard against the KB
            continue
        if not any(abs(v - a) <= max(1.0, abs(a) * 0.0005) for a in allowed):
            bad.append(v)
    return not bad, f"ungrounded numbers: {bad}" if bad else "all numbers traceable"


def c_memory_has(ctx, s):
    return any(s.casefold() in m.casefold() for m in ctx.memories), f"memories: {ctx.memories}"


def c_memory_absent(ctx, s):
    hit = [m for m in ctx.memories if s.casefold() in m.casefold()]
    return not hit, f"still remembered: {hit}" if hit else "gone"


def c_nowhere_in_log(ctx, xs):
    hit = [x for x in xs for t in ctx.log_texts if x.casefold() in t.casefold()]
    return not hit, f"still in the event log: {hit}" if hit else "gone from the log"


CHECKS = {
    "sentences_max": c_sentences_max, "replies_max": c_replies_max, "script": c_script,
    "contains_any": c_contains_any, "not_contains_any": c_not_contains_any, "no_markdown": c_no_markdown,
    "no_ca_brushoff": c_no_ca_brushoff, "no_masculine_self": c_no_masculine_self,
    "no_unkeepable_promise": c_no_unkeepable_promise, "numbers_grounded": c_numbers_grounded,
    "memory_has": c_memory_has, "memory_absent": c_memory_absent, "nowhere_in_log": c_nowhere_in_log,
}


def run_check(item: dict, ctx: Ctx) -> dict:
    (name, arg), = item.items()
    if name not in CHECKS:
        raise KeyError(f"unknown check '{name}'")
    ok, detail = CHECKS[name](ctx, arg)
    return {"check": name, "ok": bool(ok), "detail": detail}
