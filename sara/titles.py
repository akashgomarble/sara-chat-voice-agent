"""A short title for a chat, written by the model after the first exchange.

The first words of the first message are only a stand-in: "Go ahead." is a bad name for a loan chat. A title the user typed is never replaced."""
from __future__ import annotations

import logging

log = logging.getLogger("sara.titles")

SYSTEM = ("You name chats. Read the start of a conversation between a small-business owner in India and Sara, a friendly assistant, and write a title of "
          "2 to 6 words in English that says what it is about, like a good email subject: 'Loan application documents', 'Shop rent and cash flow'. "
          "Use only things that were said. No quotes, no trailing full stop, no emoji. Do not invent figures. "
          "Return JSON: {\"title\": \"...\"}")


def build_input(events) -> str:
    lines = []
    for e in events:
        if e.role in ("user", "sara") and e.text.strip() and not e.redacted:
            lines.append(f"{'User' if e.role == 'user' else 'Sara'}: {e.text.strip()[:300]}")
        if len(lines) >= 6:
            break
    return "\n".join(lines)


async def generate(llm, events) -> str | None:
    text = build_input(events)
    if not text:
        return None
    try:
        out = await llm.complete_json(system=SYSTEM, user=text, max_tokens=40)
    except Exception as e:                        # a missing title is cosmetic: the stand-in stays
        log.info("title generation failed: %s", e)
        return None
    t = str(out.get("title") or "").strip() if isinstance(out, dict) else ""
    return t or None
