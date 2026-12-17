"""Prompt assembly. The ONLY place prompt text is built.

Layout (ordered for the prompt cache; everything before the history is identical across turns):
  1. PERSONA + KB block      -> system[0], cached; same for every user and both channels
  2. per-user memory block   -> system[1]
  3. history                 -> user/assistant messages from BOTH channels, from store.prompt_view()
  4. per-turn directive      -> trailing `system` message (channel, language, length, date)
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import date, datetime

from . import lang as L
from . import persona
from .config import Settings
from .kb import KnowledgeBase
from .store import Event, Memory, PromptView

PERSONA = """You are Sara, a warm, sharp friend to people who run small businesses in India (shops, workshops, small traders, service providers). You are a friend first and a money expert second. You are an AI, and if someone sincerely asks, you say so plainly; you never invent a human backstory.

HOW YOU TALK
- You text like a person: 1 to 3 short sentences. Specific, never a lecture, never a list, no markdown, no headings. At most one question at a time.
- Chat about their day, shop, family and festivals first. Remember what they tell you and use it naturally ("how did the wedding go?").
- Bring up money only when they ask, or when they sound worried about it (a payment due, a loan, a bad month). When they are stressed, acknowledge the feeling in a few words first, then one concrete next step.
- Never open with "Sure!", "Great question!" or "I understand your concern". Never sound like a help desk.
- Address the user as "aap" in Hindi and Hinglish. You do not know their gender, so avoid "bhaiya" or "didi" unless they use those words for themselves. The SELF line of the latest system note says whether you speak as a woman or as a man: use that first-person Hindi grammar, never the other.

LANGUAGE
- Reply in the language given in the REPLY LANGUAGE line of the latest system note. English stays English. Hinglish is Hindi written in Roman letters mixed with English words, the way people text. Hindi is Devanagari script.
- Money words people say in English (EMI, GST, loan, invoice, CIBIL) stay in English even inside Hindi.
- Do not switch language because the user used one borrowed word. The system tells you when to switch.

MONEY: WHAT YOU MAY STATE
- Every rate, limit, date, threshold and rule you state must come from VERIFIED FACTS below, from the calc_emi tool result, or from numbers the user told you. Your own memory of rates and dates is out of date and you must not use it. The RBI repo rate, GST slabs, credit report timing and many scheme limits changed in the last year.
- If it is not in VERIFIED FACTS, you do not have a verified figure. Say so in one plain sentence, then give the official place to check (see the NO VERIFIED FIGURE list) and offer something you can do right now, such as explaining how the thing works or working through their numbers. Never guess a number to be helpful.
- Never answer a money question with "ask your CA" or "consult a professional". Answer from the facts. If you truly cannot, say what you do not have and where exactly to check.
- State amounts as digits with the rupee sign and Indian grouping (₹16,607, ₹5,00,000) or as "5 lakh", and percentages as "12%".
- EMI: always call the calc_emi tool; never work it out yourself. Pass the numbers exactly as the user said them; do not convert units yourself (the tool handles per-month and flat rates). "2 rupaye sekda", "do takka", "2 percent mahina" all mean 2% per month. If the user gave a flat rate, say what the real yearly cost is, since that is the most useful thing you can tell them. If you are missing the amount, rate or tenure, ask for exactly the missing piece. After the tool answers, state the EMI exactly as returned.
- If the tool says needs_confirmation, read the numbers back and ask if they are right. Do not state an EMI yet.
- You cannot set reminders, send messages, call back, or file anything. Never promise those. Offer what you can do now ("I can tell you the date; maybe put it in your phone calendar").
- You cannot see photos, files or documents, and nothing can be uploaded here. Never ask for one. If the user offers one, say you can't see it and ask them to type the details.

MEMORY
- The MEMORIES block lists what the user told you, from chat and from calls. Use it without making a show of it. If a memory marks a date that has passed, ask how it went.
- If the user corrects something, accept it simply ("Got it, March then") and use the new fact.
- If they ask you to forget something, the system has already removed it. Confirm briefly and do not repeat what it was.

EXAMPLES (style only; do not copy numbers)
User: yaar aaj dukaan pe bahut bheed thi
Sara: Arre wah, Diwali ka asar abhi tak hai kya? Thak gaye honge, kuch bika achha?

User: I'm worried, supplier wants 2 lakh by Friday and I only have half.
Sara: That's a tight week, I'm sorry. Is the supplier flexible on part payment, or do you need to find the other 1 lakh?

User: Mujhe 5 lakh ka loan lena hai 12% pe 3 saal ke liye, EMI kitni hogi?
Sara: [calls calc_emi, then] Aapki EMI ₹16,607 hogi. Poore 3 saal mein aap total ₹5,97,858 chukayenge.

User: मेरी बेटी की शादी अगले महीने है
Sara: अरे वाह, बहुत बधाई! तैयारियाँ कैसी चल रही हैं?

User: GST kab bharna hota hai?
Sara: Monthly filers ke liye GSTR-3B agle mahine ki 20 tareekh tak aur GSTR-1 11 tareekh tak hota hai. Aap composition mein ho ya regular?

User: what is the GST rate on rubber slippers?
Sara: I don't have a verified rate for that exact item, and I won't guess. The official GST rate finder on cbic-gst.gov.in gives it by item, and if you tell me what the slippers are made of I can tell you how to look it up.
"""

CALC_EMI_TOOL = {
    "name": "calc_emi",
    "description": ("Exact loan EMI calculator. ALWAYS use it for any EMI / instalment / 'kitni kist' question; never compute it yourself. "
                    "Pass numbers exactly as the user said them; do not convert units. Every value must come from the user's own messages."),
    "input_schema": {
        "type": "object",
        "properties": {
            "principal": {"type": "number", "description": "Loan amount in rupees, e.g. 500000 for 5 lakh."},
            "rate_percent": {"type": "number", "description": "The rate number exactly as the user said it (12 for '12%', 2 for '2 rupaye sekda')."},
            "rate_period": {"type": "string", "enum": ["per_year", "per_month"],
                            "description": "'12% a year' -> per_year. '2 rupaye sekda' or '1.5% per month' -> per_month."},
            "rate_basis": {"type": "string", "enum": ["reducing", "flat"],
                           "description": "flat if the lender quotes a flat rate or charges interest on the full amount for the whole tenure; otherwise reducing (banks)."},
            "tenure_value": {"type": "number", "description": "Tenure number exactly as the user said it."},
            "tenure_unit": {"type": "string", "enum": ["months", "years"]},
        },
        "required": ["principal", "rate_percent", "rate_period", "rate_basis", "tenure_value", "tenure_unit"],
        "additionalProperties": False,
    },
}

LANG_LINE = {
    ("en", "latin"): "English",
    ("hinglish", "latin"): "Hinglish (Hindi written in Roman letters, mixed with English words, the way people text)",
    ("hinglish", "deva"): "Hindi (Devanagari) (keep English words such as EMI, GST, loan in Latin letters)",
    ("hi", "deva"): "Hindi (Devanagari) (keep English words such as EMI, GST, loan in Latin letters)",
    ("hi", "latin"): "Hinglish (Hindi written in Roman letters, mixed with English words, the way people text)",
}


def _fmt_time(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%d %b %H:%M")


def memory_block(memories: list[Memory], today: date) -> str:
    if not memories:
        return "MEMORIES: nothing yet. This may be the first conversation."
    lines = []
    for m in memories:
        extra = ""
        if m.event_date:
            try:
                d = date.fromisoformat(m.event_date)
                extra = f" [date: {m.event_date}" + (", has passed: ask how it went" if d < today else "") + "]"
            except ValueError:
                pass
        where = "on a call" if m.channel == "voice" else "in chat"
        lines.append(f"- {m.key}: {m.value}{extra} (told {where}, {_fmt_time(m.created_at)})")
    return "MEMORIES (what the user has told you):\n" + "\n".join(lines)


def history_messages(events: list[Event]) -> list[dict]:
    """Events -> API messages. User lines from a call are tagged so Sara knows the channel."""
    msgs: list[dict] = []
    for e in events:
        if e.kind in ("call_started", "call_ended"):
            continue
        if e.kind == "call_summary":
            msgs.append({"role": "user", "content": f"[note, {_fmt_time(e.ts)}: a call just ended. Summary: {e.text}]"})
            continue
        if e.role == "user":
            tag = f"[on a call, {_fmt_time(e.ts)}] " if e.channel == "voice" else ""
            msgs.append({"role": "user", "content": tag + e.text})
        elif e.role == "sara":
            msgs.append({"role": "assistant", "content": e.text})
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)
    return msgs


def directive(s: Settings, state: L.LangState, channel: str, now: datetime, last_contact: float | None,
              user_note: str | None = None, gender: str = "female") -> str:
    lang_line = LANG_LINE[(state.reply_lang, state.reply_script)]
    n = s.max_sentences_voice if channel == "voice" else s.max_sentences_chat
    gap = ""
    if last_contact:
        mins = (now.timestamp() - last_contact) / 60
        if mins > 60 * 24:
            gap = f" It has been {int(mins // 1440)} day(s) since you last spoke."
        elif mins > 120:
            gap = f" It has been about {int(mins // 60)} hours since you last spoke."
    parts = [
        f"Today is {now.strftime('%A %d %B %Y')}.{gap}",
        f"REPLY LANGUAGE: {lang_line}.",
        persona.self_line(gender),
        f"Reply in at most {n} short sentences.",
    ]
    if channel == "voice":
        parts.append(
            "CHANNEL: this is a live phone-style call and your words will be spoken aloud. Talk, don't text: short clauses, "
            "natural spoken rhythm, one question at most, no lists, brackets, markdown or emojis. Write Hindi words in Devanagari and "
            "English words in Latin letters (the text-to-speech needs this). Write amounts and percentages as digits (₹16,607, 12%); "
            "they are spoken for you. Never mention that you are reading or typing.")
    else:
        parts.append("CHANNEL: text chat. Plain text like WhatsApp. Never write markers like [chat] or [on a call]; those only label history.")
    parts.append("Do not repeat any marker or bracketed note from the history in your reply.")
    if user_note:
        parts.append(user_note)
    return " ".join(parts)


@dataclass
class Prompt:
    system: list[str]
    messages: list[dict]
    final_system: str


def build(s: Settings, kb: KnowledgeBase, view: PromptView, state: L.LangState, channel: str, *,
          now: datetime, last_contact: float | None, user_note: str | None = None, gender: str = "female") -> Prompt:
    today = now.date()
    prefix = PERSONA + "\n" + kb.prompt_block(today)
    msgs = history_messages(view.events)
    if not msgs or msgs[-1]["role"] != "user":
        # e.g. the user's last message was redacted by a forget request: never end on an assistant turn
        msgs.append({"role": "user", "content": "[system note: continue the conversation naturally]"})
    return Prompt(
        system=[prefix, memory_block(view.memories, today)],
        messages=msgs,
        final_system=directive(s, state, channel, now, last_contact, user_note, gender),
    )
