from __future__ import annotations

import json
import re


def last_event_id(user_text: str) -> int:
    ids = re.findall(r"\[e(\d+)\]", user_text)
    return int(ids[-1]) if ids else 0


def json_router(extract=None, plan=None, summary=None):
    """Dispatch complete_json calls by what they are asking for."""
    def h(system: str, user: str):
        if "decide what a user wants" in system:
            return plan(system, user) if plan else {"terms": [], "memory_ids": [], "event_ids": []}
        if "maintain a small memory" in system:
            return extract(system, user) if extract else {"ops": []}
        if "Summarise this phone call" in system:
            return summary(system, user) if summary else {"summary": "talked about the shop"}
        return {}
    return h


def emi_handler(principal=500000, rate=12, period="per_year", basis="reducing", tv=3, unit="years", reply=None):
    """Model that calls calc_emi once, then states the exact EMI from the tool."""
    def h(call):
        if not call.has_tool_result:
            return ("tool", "calc_emi", dict(principal=principal, rate_percent=rate, rate_period=period,
                                             rate_basis=basis, tenure_value=tv, tenure_unit=unit))
        out = call.tool_result_json
        if "error" in out or out.get("needs_confirmation"):
            return "Ek baar confirm kar loon, amount, rate aur kitne saal ka chahiye?"
        return reply(out) if reply else f"Aapki EMI {out['figures_for_reply']['emi']} hogi."
    return h
