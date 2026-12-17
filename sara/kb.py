"""Curated finance facts. What Sara may state as fact, and where each fact comes from.

Design choice (see PLAN.md): a small curated, versioned file beats RAG over scraped pages for
this product. Every number Sara can legitimately say is in this file, so the reply guard can
check numbers against it, and a reviewer can read the whole KB in ten minutes. The price is
coverage; `unverified` lists what we deliberately do not claim.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

import yaml

from . import numbers

SERVED_STATUSES = {"official", "secondary"}


@dataclass(frozen=True)
class Fact:
    id: str
    topic: str
    text: str
    as_of: date
    source: str
    status: str
    volatility: str = "low"
    review_by: date | None = None
    human_verified_on: date | None = None

    def stale(self, today: date) -> bool:
        return self.review_by is not None and today > self.review_by


@dataclass(frozen=True)
class Unverified:
    topic: str
    check: str


class KnowledgeBase:
    def __init__(self, facts: list[Fact], unverified: list[Unverified], version: str):
        self.facts = facts
        self.unverified = unverified
        self.version = version

    @classmethod
    def load(cls, path: str | Path) -> "KnowledgeBase":
        raw = yaml.safe_load(Path(path).read_text())
        facts: list[Fact] = []
        seen: set[str] = set()
        for f in raw.get("facts", []):
            if f["id"] in seen:
                raise ValueError(f"duplicate fact id {f['id']}")
            seen.add(f["id"])
            if f["status"] not in SERVED_STATUSES | {"unverified"}:
                raise ValueError(f"{f['id']}: bad status {f['status']}")
            for req in ("text", "as_of", "source", "topic"):
                if not f.get(req):
                    raise ValueError(f"{f['id']}: missing {req}")
            facts.append(Fact(
                id=f["id"], topic=f["topic"], text=f["text"].strip(), as_of=_d(f["as_of"]), source=f["source"],
                status=f["status"], volatility=f.get("volatility", "low"),
                review_by=_d(f.get("review_by")), human_verified_on=_d(f.get("human_verified_on")),
            ))
        unv = [Unverified(u["topic"], u["check"]) for u in raw.get("unverified", [])]
        return cls(facts, unv, str(raw.get("version", "")))

    # ---- what the model is allowed to see -------------------------------------
    def served(self) -> list[Fact]:
        """Only verified rows. `unverified` status can never reach the prompt."""
        return [f for f in self.facts if f.status in SERVED_STATUSES]

    def select(self, _turn_text: str = "") -> list[Fact]:
        """Which facts go into this turn's prompt. v1: all served rows (~2K tokens, so they stay in
        the cached prefix and a money question costs no extra round trip). Scaling to hundreds of
        facts means changing only this function."""
        return self.served()

    def prompt_block(self, today: date) -> str:
        lines = []
        for f in self.select():
            flag = " [REVIEW OVERDUE: say you are not sure it is current]" if f.stale(today) else ""
            lines.append(f"- ({f.topic}) {f.text} [as of {f.as_of.isoformat()}]{flag}")
        unv = "\n".join(f"- {u.topic} -> official place to check: {u.check}" for u in self.unverified)
        return ("VERIFIED FACTS (the only source for rates, limits, dates and rules):\n" + "\n".join(lines)
                + "\n\nNO VERIFIED FIGURE (do not guess these; say so plainly, then give the official place to check "
                  "and offer what you can do):\n" + unv)

    # ---- guard support ----------------------------------------------------------
    def allowed(self, today: date) -> dict[str, set[Decimal]]:
        """Numbers Sara may state, by kind. A percent in a reply must be a percent in a fact (or one
        the user or a tool produced); same for amounts and years. Stricter than one flat set."""
        out: dict[str, set[Decimal]] = {"amount": set(), "percent": set(), "year": set(), "day": set()}
        for f in self.select():
            for m in numbers.scan(f.text):
                if m.kind in out:
                    out[m.kind].add(m.value.normalize())
                elif m.kind == "date":
                    out["day"].add(m.value.normalize())
            for d in (f.as_of, f.review_by):
                if d:
                    out["year"].add(Decimal(d.year))
                    out["day"].add(Decimal(d.day))
        out["year"] |= {Decimal(today.year), Decimal(today.year - 1)}
        out["day"].add(Decimal(today.day))
        return out

    def needs_human_check(self) -> list[Fact]:
        return [f for f in self.served() if f.human_verified_on is None]

    def overdue(self, today: date) -> list[Fact]:
        return [f for f in self.served() if f.stale(today)]


def _d(v) -> date | None:
    if v is None:
        return None
    if isinstance(v, date):
        return v
    return date.fromisoformat(str(v))
