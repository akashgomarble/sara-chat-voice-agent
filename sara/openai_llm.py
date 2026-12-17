"""OpenAI adapter for the `LLM` interface (Chat Completions, streaming, function calling).

The brain keeps ONE canonical history format (Anthropic-shaped content blocks: text / tool_use / tool_result).
This adapter translates at its own boundary, in both directions, so nothing above it knows which vendor answered
(that matters for hedging and failover between providers, where one turn can span two vendors).

Facts this file relies on, from the OpenAI docs read 2026-12-15 (developers.openai.com/api/docs):
  * `max_completion_tokens` replaces `max_tokens`; it counts reasoning tokens too.
  * Chat Completions supports tool calling only with `reasoning_effort="none"` (GPT-5.4+), and not at all on
    GPT-6 Astra / GPT-6.1 Sol (they need the Responses API): use luna / terra here.
  * Prompt caching is automatic for a stable prefix; `usage.prompt_tokens_details.cached_tokens` reports hits.
  * The final usage chunk is lost if a stream is cancelled, so a barge-in under-counts spend; OpenAI's own account limit is the hard stop.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from .config import Settings
from .llm import LLMError, LLMEvent, ToolUse, parse_json_loose

# $ per 1M tokens (input, output) from the OpenAI models page. Cached input is billed at the full input rate on
# purpose: the budget guard should over-count, never under-count.
PRICES: dict[str, tuple[float, float]] = {
    "gpt-6-luna": (0.10, 0.50), "gpt-6.1-terra": (1.0, 5.0), "gpt-6.2-sol": (2.0, 10.0), "gpt-6.3-astra": (8.0, 40.0),
}


class BudgetExhausted(LLMError):
    """The configured spend limit for this process was reached; no further OpenAI calls are made."""


@dataclass
class Spend:
    usd: float = 0.0
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0


SPEND = Spend()                       # process-wide: one budget across instances (primary + fallback)


def reset_spend() -> None:
    SPEND.usd = 0.0
    SPEND.calls = SPEND.input_tokens = SPEND.output_tokens = SPEND.cached_tokens = 0


ASSUMED = (1.0, 5.0)    # a model not on the price list is counted at $1 / $5 per 1M (a stated assumption, not a quote)


def cost_usd(model: str, in_tok: int, out_tok: int) -> float:
    pin, pout = PRICES.get(model, ASSUMED)
    return (in_tok * pin + out_tok * pout) / 1_000_000


# ---------------------------------------------------------------------------------------------------- translation
def _block(b: Any) -> dict:
    """A history block as a plain dict, whichever vendor's SDK object (or our dict) it is."""
    if isinstance(b, dict):
        return b
    t = getattr(b, "type", None)
    if t == "text":
        return {"type": "text", "text": b.text}
    if t == "tool_use":
        return {"type": "tool_use", "id": b.id, "name": b.name, "input": dict(b.input)}
    return {"type": t or "unknown"}                                # thinking blocks etc.: not part of the conversation


def to_openai_messages(system: list[str], messages: list[dict], final_system: str | None) -> list[dict]:
    out: list[dict] = [{"role": "system", "content": t} for t in system if t]    # stable prefix first: automatic caching
    for m in messages:
        role, c = m["role"], m["content"]
        if role == "system":
            out.append({"role": "system", "content": c if isinstance(c, str) else json.dumps(c, ensure_ascii=False)})
        elif isinstance(c, str):
            out.append({"role": role, "content": c})
        else:
            blocks = [_block(b) for b in c]
            if role == "assistant":
                text = "".join(b.get("text", "") for b in blocks if b["type"] == "text")
                calls = [{"id": b["id"], "type": "function",
                          "function": {"name": b["name"], "arguments": json.dumps(b.get("input", {}), ensure_ascii=False)}}
                         for b in blocks if b["type"] == "tool_use"]
                if text or calls:
                    msg: dict = {"role": "assistant", "content": text or None}
                    if calls:
                        msg["tool_calls"] = calls
                    out.append(msg)
            else:
                for b in blocks:
                    if b["type"] == "tool_result":
                        body = b.get("content", "")
                        out.append({"role": "tool", "tool_call_id": b["tool_use_id"],
                                    "content": body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)})
                    elif b["type"] == "text":
                        out.append({"role": "user", "content": b["text"]})
    if final_system:
        out.append({"role": "system", "content": final_system})      # per-turn directive last, so the cached prefix is intact
    return out


def to_openai_tools(tools: list[dict]) -> list[dict]:
    return [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                              "parameters": t["input_schema"]}} for t in tools]


STOP = {"length": "max_tokens", "content_filter": "refusal"}


# ---------------------------------------------------------------------------------------------------- adapter
class OpenAILLM:
    def __init__(self, s: Settings, model: str | None = None, client: Any = None):
        self.s = s
        self.model = model or s.openai_model
        self.effort = s.openai_effort
        self.label = f"openai:{self.model}"
        if client is None:
            from openai import AsyncOpenAI
            # With ResilientLLM in front, retries are its job (one policy, not SDK retries multiplied by ours).
            client = AsyncOpenAI(max_retries=0 if s.resilient else 2, timeout=60.0)
        self.client = client

    def _model_for(self, role: str) -> str:
        return self.s.openai_voice_model if (role == "voice" and self.s.openai_voice_model) else self.model

    def _guard_budget(self) -> None:
        if SPEND.usd >= self.s.openai_budget_usd:
            raise BudgetExhausted(f"OpenAI spend guard: ${SPEND.usd:.3f} of ${self.s.openai_budget_usd:.2f} used")

    def _account(self, usage: Any, model: str | None = None) -> dict:
        if usage is None:
            return {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}
        pin, pout = int(getattr(usage, "prompt_tokens", 0) or 0), int(getattr(usage, "completion_tokens", 0) or 0)
        det = getattr(usage, "prompt_tokens_details", None)
        cached = int(getattr(det, "cached_tokens", 0) or 0) if det else 0
        SPEND.usd += cost_usd(model or self.model, pin, pout)
        SPEND.calls += 1
        SPEND.input_tokens += pin
        SPEND.output_tokens += pout
        SPEND.cached_tokens += cached
        return {"input": pin, "output": pout, "cache_read": cached, "cache_write": 0}

    async def stream(self, *, system, messages, tools, max_tokens, final_system=None, role="chat"):
        self._guard_budget()
        model = self._model_for(role)
        params: dict[str, Any] = dict(
            model=model, messages=to_openai_messages(system, messages, final_system), stream=True,
            stream_options={"include_usage": True}, max_completion_tokens=max_tokens)
        if tools:
            params["tools"] = to_openai_tools(tools)
        if self.effort:
            params["reasoning_effort"] = self.effort
        stream = await self.client.chat.completions.create(**params)
        parts: list[str] = []
        calls: dict[int, dict] = {}
        finish, usage = None, None
        try:
            async for ch in stream:
                if getattr(ch, "usage", None):
                    usage = ch.usage
                if not ch.choices:
                    continue
                c = ch.choices[0]
                d = c.delta
                if d is not None and d.content:
                    parts.append(d.content)
                    yield LLMEvent("text", text=d.content)
                for tc in (getattr(d, "tool_calls", None) or []):
                    slot = calls.setdefault(tc.index, {"id": "", "name": "", "args": ""})
                    if tc.id:
                        slot["id"] = tc.id
                    fn = tc.function
                    if fn is not None:
                        if fn.name and not slot["name"]:
                            slot["name"] = fn.name
                        if fn.arguments:
                            slot["args"] += fn.arguments
                if c.finish_reason:
                    finish = c.finish_reason
        finally:
            close = getattr(stream, "close", None)
            if close:
                await close()                                    # barge-in / cancel: stop the request, stop paying for tokens
        content: list[dict] = []
        text = "".join(parts)
        if text:
            content.append({"type": "text", "text": text})
        for idx in sorted(calls):
            slot = calls[idx]
            try:
                args = json.loads(slot["args"]) if slot["args"].strip() else {}
                if not isinstance(args, dict):
                    args = {}
            except json.JSONDecodeError:
                args = {}                                         # truncated/garbled arguments: the tool's own validation says what is missing
            tu = ToolUse(slot["id"] or f"call_{idx}", slot["name"], args)
            content.append({"type": "tool_use", "id": tu.id, "name": tu.name, "input": tu.input})
            yield LLMEvent("tool_use", tool=tu)
        stop = "tool_use" if calls else STOP.get(finish or "", "end_turn")
        yield LLMEvent("done", stop_reason=stop, assistant_content=content, usage={**self._account(usage, model), "model": model})

    async def complete_json(self, *, system, user, max_tokens=500):
        self._guard_budget()
        params: dict[str, Any] = dict(model=self.model, max_completion_tokens=max_tokens,
                                      messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
        if self.effort:
            params["reasoning_effort"] = self.effort
        r = await self.client.chat.completions.create(**params)
        self._account(getattr(r, "usage", None))
        return parse_json_loose(r.choices[0].message.content or "")
