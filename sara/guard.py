"""The reply guard. Code, not prompt: this is where "Sara never makes up a number" is enforced.

Two entry points:
  check()          whole chat reply: style + language + numbers
  check_sentence() one sentence before it is spoken: the checks that matter even mid-stream
                   (numbers, banned phrases, promises, tool-shaped text), no length rule

What it guarantees:  every rupee amount, percentage and year in a reply is one of
  (a) in a verified KB fact, (b) in this turn's calc_emi output, (c) a number the user said,
  (d) in an active memory.  Numbers are compared by value after normalising, so "5 lakh",
  "paanch lakh", "पाँच लाख" and "₹5,00,000" are all 500000.
What it does NOT guarantee: that a real number is attached to the right claim ("GST is 6%"
  when 6% is the composition rate). Scripted per-fact evals and the judge cover that.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal as D

from . import lang as L
from . import numbers


@dataclass
class GuardContext:
    today: date
    allowed: dict[str, set[D]]                    # from KnowledgeBase.allowed(): amount/percent/year/day
    grounded: set[D] = field(default_factory=set)  # any value from user messages, memories, tool outputs
    emi_expected: int | None = None                # if calc_emi succeeded this turn, the reply must state it
    expected_script: str = "latin"
    max_sentences: int = 3
    strict_numbers: bool = True
    persona_gender: str = "female"                 # how Sara speaks for this profile: the opposite first-person grammar is a violation


@dataclass
class GuardResult:
    ok: bool
    violations: list[str]

    def __bool__(self) -> bool:
        return self.ok


_BANNED = [re.compile(p, re.I) for p in [
    r"\b(ask|consult|check with|talk to|speak (to|with)|contact|see|approach)\s+(a|an|your|the|my)?\s*(ca|c\.a\.|chartered accountant|tax (professional|advisor|adviser|consultant)|financial (advisor|adviser|planner)|accountant)\b",
    r"\b(consult|ask)\s+a\s+professional\b",
    r"\bapne\s+ca\s+se\b", r"\bca\s+se\s+(puch|pooch|baat|mil|consult|salah|sampark)\w*",
    r"\bkisi\s+(ca|professional|accountant|advisor)\s+se\b",
    r"सीए\s*से", r"चार्टर्ड\s*अकाउंटेंट\s*से", r"किसी\s*(प्रोफेशनल|एकाउंटेंट|अकाउंटेंट)\s*से",
]]

_PROMISES = [re.compile(p, re.I) for p in [
    r"\bI(?:'ll| will| can| shall)\s+(?:remind|call you|ring you|message you|text you|ping you|email|notify|follow up|file (?:it|your|the)|send (?:you|a reminder))",
    r"\b(?:set|setting) (?:a|an|the) (?:reminder|alarm)",
    r"\byaad\s+dila\s*(?:dungi|doongi|dun|dungi)\b", r"\bremind\s+kar\s*(?:dungi|doongi|dun)\b",
    r"\bmain\s+(?:aapko\s+|tumhe\s+)?(?:call|message|msg|text|whatsapp)\s+kar\w*", r"\bbhej\s+(?:dungi|doongi)\b",
    r"\bfile\s+kar\s*(?:dungi|doongi)\b",
    r"\bmain\s+(?:\S+\s+){0,5}?(?:call|message|msg|text|whatsapp|email|phone)\s+kar\s*(?:ungi|dungi|doongi)\b",   # "main kal subah aapko call karungi"
    r"याद\s*दिला\s*(?:दूँगी|दूंगी|ऊँगी|ऊंगी)", r"कॉल\s*करूँगी", r"भेज\s*दूँगी", r"फाइल\s*कर\s*दूँगी",
]]

# Sara cannot see photos, files or documents (out of scope); asking for one promises something that will not work
_FILE_ASKS = [re.compile(p, re.I) for p in [
    r"\b(?:send|upload|share|attach|forward)\s+(?:me\s+)?(?:the\s+|a\s+|your\s+|that\s+)?(?:photo|picture|pic|image|screenshot|scan|invoice|bill|receipt|document|file|pdf)s?\b",
    r"\b(?:photo|picture|pic|image|screenshot|invoice|bill|document|file|pdf)\s+(?:\S+\s+){0,3}?(?:upload|bhej|share|attach|forward)\s*(?:kar\s*)?(?:dijiye|dijie|dijiyega|kijiye|karo|kariye|do|dein|de)\b",
    r"\b(?:upload|attach)\s*(?:kar\s*)?(?:dijiye|dijie|dijiyega|kijiye|kariye|karo|karein)\b",       # not "bhej": "payment bhej dijiye" is advice
    r"(?:फोटो|तस्वीर|बिल|इनवॉइस|डॉक्यूमेंट|फ़ाइल|फाइल)[^.!?।\n]{0,20}(?:भेज|अपलोड|शेयर)\s*(?:कर\s*)?(?:दीजिए|दीजिये|करें|करो|दो)",
]]

_MASCULINE = [re.compile(p, re.I) for p in [
    r"\b(?:main|mai|mein)\b[^.!?\n]{0,30}\b(?:karunga|dunga|bataunga|chahunga|sunaunga|dekhunga|bolunga|samjhaunga|karta hoon|karta hu|raha hoon|raha hu|sakta hoon|sakta hu|jaanta hoon|janta hoon|samajhta hoon)\b",
    r"मैं[^.!?\n]{0,30}(?:करूँगा|करूंगा|दूँगा|दूंगा|बताऊँगा|करता हूँ|रहा हूँ|सकता हूँ|जानता हूँ|समझता हूँ)",
]]

_FEMININE = [re.compile(p, re.I) for p in [
    r"\b(?:main|mai|mein)\b[^.!?\n]{0,30}\b(?:karungi|dungi|bataungi|chahungi|sunaungi|dekhungi|bolungi|samjhaungi|karti hoon|karti hu|rahi hoon|rahi hu|sakti hoon|sakti hu|jaanti hoon|janti hoon|samajhti hoon)\b",
    r"मैं[^.!?\n]{0,30}(?:करूँगी|करूंगी|दूँगी|दूंगी|बताऊँगी|करती हूँ|रही हूँ|सकती हूँ|जानती हूँ|समझती हूँ)",
]]

# Sara writes English, Hindi (Devanagari) and Roman Hinglish. A letter from any other script is a model slip (a real run put a
# Gujarati word inside a Hindi sentence), and TTS would read it with the wrong voice.
FOREIGN_SCRIPT = re.compile("[\u0600-\u06FF\u0400-\u04FF\u0980-\u09FF\u0A00-\u0A7F\u0A80-\u0AFF\u0B00-\u0B7F\u0B80-\u0BFF"
                            "\u0C00-\u0C7F\u0C80-\u0CFF\u0D00-\u0D7F\u4E00-\u9FFF\u3040-\u30FF\uAC00-\uD7AF]")
_FOREIGN_WORD = re.compile(r"\S*" + FOREIGN_SCRIPT.pattern + r"\S*")


def strip_foreign_script(text: str) -> str:
    return re.sub(r"\s{2,}", " ", _FOREIGN_WORD.sub("", text)).strip()


_MARKDOWN = re.compile(r"\*\*|__|```|^\s{0,3}#{1,6}\s|^\s*[-*•]\s+\S|^\s*\d+[.)]\s+\S", re.M)
_TOOLISH = re.compile(r"</?\s*(?:tool|function|thinking|invoke|antml|calc_emi)\b|calc_emi\s*\(|\"principal\"\s*:|\bfunction_calls\b", re.I)
_SENT_SPLIT = re.compile(r"(?<=[.!?।])\s+(?=\S)")


def sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT_SPLIT.split(text.strip()) if s.strip()]


def _number_violations(text: str, ctx: GuardContext) -> list[str]:
    out: list[str] = []
    grounded = {x.normalize() for x in ctx.grounded}
    saw_emi = ctx.emi_expected is None
    for m in numbers.scan(text):
        v = m.value.normalize()
        if ctx.emi_expected is not None and m.kind == "amount" and m.value == D(ctx.emi_expected):
            saw_emi = True
        if m.kind == "amount":
            ok = v in ctx.allowed.get("amount", set()) or v in grounded
        elif m.kind == "percent":
            ok = v in ctx.allowed.get("percent", set()) or v in grounded
        elif m.kind == "year":
            ok = v in ctx.allowed.get("year", set()) or v in grounded
        elif m.kind == "date":
            ok = v in ctx.allowed.get("day", set()) or v in grounded
        else:
            ok = True
        if not ok:
            out.append(f"unsupported_{m.kind}:{m.raw}")
    if not saw_emi:
        out.append(f"emi_figure_missing:{ctx.emi_expected}")
    return out


def check_sentence(text: str, ctx: GuardContext) -> GuardResult:
    v: list[str] = []
    if _TOOLISH.search(text):
        v.append("tool_shaped_text")
    if FOREIGN_SCRIPT.search(text):
        v.append("foreign_script")
    for rx in _BANNED:
        if rx.search(text):
            v.append("ca_brush_off")
            break
    for rx in _PROMISES:
        if rx.search(text):
            v.append("unkeepable_promise")
            break
    for rx in _FILE_ASKS:
        if rx.search(text):
            v.append("asks_for_file")
            break
    male = ctx.persona_gender == "male"
    for rx in (_FEMININE if male else _MASCULINE):
        if rx.search(text):
            v.append("feminine_self_reference" if male else "masculine_self_reference")
            break
    if ctx.strict_numbers:
        # emi_figure_missing is a whole-reply property; skip it per sentence
        per = GuardContext(**{**ctx.__dict__, "emi_expected": None})
        v += _number_violations(text, per)
    return GuardResult(not v, v)


def check(text: str, ctx: GuardContext) -> GuardResult:
    v: list[str] = []
    if not text.strip():
        return GuardResult(False, ["empty"])
    n = len(sentences(text))
    if n > ctx.max_sentences:
        v.append(f"too_long:{n}>{ctx.max_sentences}")
    if _MARKDOWN.search(text):
        v.append("markdown")
    ratio = L.script_ratio(text)
    if ctx.expected_script == "latin" and ratio > 0.10:
        v.append("wrong_script:expected_latin")
    if ctx.expected_script == "deva" and ratio < 0.30:
        v.append("wrong_script:expected_devanagari")
    v += check_sentence(text, ctx).violations if ctx.strict_numbers else [
        x for x in check_sentence(text, ctx).violations]
    if ctx.strict_numbers and ctx.emi_expected is not None:
        v += [x for x in _number_violations(text, ctx) if x.startswith("emi_figure_missing")]
    # de-dup, keep order
    seen, out = set(), []
    for x in v:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return GuardResult(not out, out)


def trim_to_sentences(text: str, n: int) -> str:
    return " ".join(sentences(text)[:n])


_ADVICE = {
    "too_long": "Keep it to at most {n} short sentences.",
    "markdown": "No markdown, lists or bullets. Plain texting.",
    "wrong_script": "Use the required script for this reply.",
    "unsupported_amount": "You stated a rupee amount that is not in the verified facts, the calculator output, or the user's words. Remove it or say you do not have a verified figure.",
    "unsupported_percent": "You stated a percentage that is not in the verified facts, the calculator output, or the user's words. Remove it or say you do not have a verified figure.",
    "unsupported_year": "You stated a year/date that is not in the verified facts. Remove it.",
    "unsupported_date": "You stated a date that is not in the verified facts. Remove it.",
    "ca_brush_off": "Do not send the user to a CA or professional as the answer. Answer with what you know, or say what you do not have and name the official place to check.",
    "unkeepable_promise": "You cannot send reminders, calls or messages. Do not promise them; offer what you can do now.",
    "masculine_self_reference": "You speak as a woman. Use feminine first-person forms (karti hoon, karungi, dungi).",
    "feminine_self_reference": "You speak as a man. Use masculine first-person forms (karta hoon, karunga, dunga).",
    "asks_for_file": "You cannot see photos, files or documents, and nothing can be uploaded here. Say so in a few words and ask the user to type the details (item, amount) instead.",
    "tool_shaped_text": "Never write tool calls or XML-like tags in the reply.",
    "emi_figure_missing": "State the exact EMI figure from the calculator.",
    "empty": "Reply with a short message.",
    "foreign_script": "Use only Latin letters and Devanagari. Do not write any other script.",
    "truncated": "Your last draft was cut off. Write a shorter reply and finish every sentence.",
}


def corrective_note(violations: list[str], max_sentences: int) -> str:
    seen, lines = set(), []
    for v in violations:
        key = v.split(":")[0]
        if key in seen:
            continue
        seen.add(key)
        lines.append(_ADVICE.get(key, key).format(n=max_sentences))
    return "Your last draft was rejected. Fix and reply again. " + " ".join(lines)
