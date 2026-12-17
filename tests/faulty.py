"""Fault injection for the inference layer. FakeLLM plays a script, one plan per stream() call, and can
hang, fail before the first event, die mid-stream, run out of tokens, or call tools. It records what the
brain asked of it, and whether each request was actually closed (so we can prove barge-in stops the model)."""
from __future__ import annotations

import asyncio
import json

from sara.llm import LLMEvent, ToolUse


class HttpErr(Exception):
    def __init__(self, status_code: int, msg: str = "boom"):
        super().__init__(f"{status_code} {msg}")
        self.status_code = status_code


class FakeLLM:
    """plan keys: parts (str chunks or ("tool", name, input)), stop, delay_first, raise_first,
    die_after (raise `exc` after N parts), hang_after_parts (block forever once the parts are out), usage, json."""

    def __init__(self, plans: list[dict], label: str = "fake"):
        self.plans, self.label = list(plans), label
        self.calls: list[dict] = []
        self.closed = 0
        self.started = 0
        self.json_calls = 0

    async def stream(self, *, system, messages, tools, max_tokens, final_system=None, role="chat"):
        n = len(self.calls)
        plan = self.plans[min(n, len(self.plans) - 1)]
        self.calls.append(dict(max_tokens=max_tokens, role=role, messages=list(messages), final_system=final_system))
        self.started += 1
        try:
            if plan.get("delay_first"):
                await asyncio.sleep(plan["delay_first"])
            if plan.get("raise_first"):
                raise plan["raise_first"]
            content, emitted = [], 0
            for part in plan.get("parts", []):
                if plan.get("die_after") is not None and emitted >= plan["die_after"]:
                    raise plan.get("exc", ConnectionError("stream reset"))
                if isinstance(part, str):
                    content.append({"type": "text", "text": part})
                    yield LLMEvent("text", text=part)
                else:
                    _, name, inp = part
                    tu = ToolUse(f"tu{n}_{len(content)}", name, inp)
                    content.append({"type": "tool_use", "id": tu.id, "name": name, "input": inp})
                    yield LLMEvent("tool_use", tool=tu)
                emitted += 1
                if plan.get("part_delay"):
                    await asyncio.sleep(plan["part_delay"])
            if plan.get("die_after") is not None and emitted >= plan["die_after"] and "exc" in plan:
                raise plan["exc"]
            if plan.get("hang_after_parts"):
                await asyncio.sleep(3600)
            has_tool = any(c["type"] == "tool_use" for c in content)
            stop = plan.get("stop") or ("tool_use" if has_tool else "end_turn")
            yield LLMEvent("done", stop_reason=stop, assistant_content=content, usage=plan.get("usage", {"input": 1, "output": 1}))
        finally:
            self.closed += 1

    async def complete_json(self, *, system, user, max_tokens=500):
        self.json_calls += 1
        plan = self.plans[min(self.json_calls - 1, len(self.plans) - 1)]
        if plan.get("raise_first"):
            raise plan["raise_first"]
        if plan.get("delay_first"):
            await asyncio.sleep(plan["delay_first"])
        return plan.get("json", {"ops": []})


def emi_args(**over):
    a = dict(principal=500000, rate_percent=12, rate_period="per_year", rate_basis="reducing", tenure_value=3, tenure_unit="years")
    a.update(over)
    return a
