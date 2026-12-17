"""LLM layer. A tiny interface so the brain never touches a vendor SDK directly.

  AnthropicLLM  real replies (Claude Haiku 5.5 by default)
  ScriptedLLM   deterministic test double: tests drive the brain without keys or network
  OfflineLLM    rule-based demo mode so the UI can be tried with no key (clearly labelled)
"""
from __future__ import annotations

import asyncio
import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Awaitable, Callable, Protocol

from . import numbers
from .config import Settings


@dataclass
class ToolUse:
    id: str
    name: str
    input: dict


@dataclass
class LLMEvent:
    kind: str                       # text | tool_use | done
    text: str = ""
    tool: ToolUse | None = None
    stop_reason: str = ""
    assistant_content: Any = None   # opaque: append to messages when continuing a tool loop
    usage: dict = field(default_factory=dict)
    meta: dict = field(default_factory=dict)   # set by ResilientLLM on `done`: attempts, hedged, backend, faults, first_event_ms


class LLMError(Exception):
    """Base for failures the brain knows how to handle."""


class LLMUnavailable(LLMError):
    """No attempt produced a first event (timeouts, overload, auth). Nothing reached the caller."""


class StreamBroken(LLMError):
    """The stream died AFTER the caller already received output. It must not be retried silently:
    chat regenerates, voice keeps what was already said and speaks a recovery line."""


TRUNCATED = ("max_tokens", "length")


class LLM(Protocol):
    def stream(self, *, system: list[str], messages: list[dict], tools: list[dict], max_tokens: int,
               final_system: str | None = None, role: str = "chat") -> AsyncIterator[LLMEvent]: ...

    async def complete_json(self, *, system: str, user: str, max_tokens: int = 500) -> dict: ...


def parse_json_loose(text: str) -> dict:
    """Models sometimes wrap JSON in fences or prose. Take the outermost object; raise if there is none."""
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    a, b = t.find("{"), t.rfind("}")
    if a < 0 or b < a:
        raise ValueError("no JSON object in model output")
    return json.loads(t[a:b + 1])


# ---------------------------------------------------------------------------------------------
class AnthropicLLM:
    """Claude via the official SDK.

    Settings worth knowing (checked against the API reference, Dec 2026):
      * Haiku 5.5 effort defaults to `medium`: we set it explicitly (low) for chat/voice latency.
      * Sampling params (temperature, top_p) are rejected, so determinism comes from the guard and tests.
      * thinking=adaptive by default. `disabled` is faster but on some models can make the model
        write a tool call as visible text; the guard rejects tool-shaped text either way.
      * The shared system prefix carries cache_control so chat and voice share one prompt cache.
      * The per-turn directive goes in a trailing `system` message, which keeps the cached prefix intact.
    """

    def __init__(self, s: Settings):
        from anthropic import AsyncAnthropic
        self.s = s
        # With ResilientLLM in front, retries are its job (one policy, not SDK retries multiplied by ours).
        self.client = AsyncAnthropic(max_retries=0 if s.resilient else 2, timeout=60.0)

    def _extra(self) -> dict:
        return {"output_config": {"effort": self.s.effort}}

    def _thinking(self) -> dict:
        return {"type": "disabled"} if self.s.thinking == "disabled" else {"type": "adaptive"}

    async def stream(self, *, system, messages, tools, max_tokens, final_system=None, role="chat"):
        blocks = [{"type": "text", "text": system[0], "cache_control": {"type": "ephemeral"}}]
        blocks += [{"type": "text", "text": t} for t in system[1:] if t]
        msgs = list(messages)
        if final_system:
            msgs.append({"role": "system", "content": final_system})
        params: dict[str, Any] = dict(model=self.s.model, max_tokens=max_tokens, system=blocks, messages=msgs,
                                      thinking=self._thinking(), extra_body=self._extra())
        if tools:
            params["tools"] = tools
        async with self.client.messages.stream(**params) as st:
            async for t in st.text_stream:
                yield LLMEvent("text", text=t)
            final = await st.get_final_message()
        for b in final.content:
            if b.type == "tool_use":
                yield LLMEvent("tool_use", tool=ToolUse(b.id, b.name, dict(b.input)))
        u = final.usage
        usage = {"input": u.input_tokens, "output": u.output_tokens,
                 "cache_read": getattr(u, "cache_read_input_tokens", 0) or 0,
                 "cache_write": getattr(u, "cache_creation_input_tokens", 0) or 0}
        yield LLMEvent("done", stop_reason=final.stop_reason or "", assistant_content=final.content, usage=usage)

    async def complete_json(self, *, system, user, max_tokens=500):
        r = await self.client.messages.create(
            model=self.s.extractor_model, max_tokens=max_tokens, system=system,
            messages=[{"role": "user", "content": user}], thinking={"type": "adaptive"}, extra_body=self._extra())
        text = "".join(b.text for b in r.content if b.type == "text")
        return parse_json_loose(text)


# ---------------------------------------------------------------------------------------------
Part = str | tuple  # "text"  or  ("tool", name, input)


class ScriptedLLM:
    """Test double. `handler(call)` returns what the model 'says': a string, a ("tool", name, input)
    tuple, or a list of those. `call` is a ScriptedCall with the full request so tests can assert on
    the prompt the model was given. Text streams word by word with `delay` between words so tests
    can exercise cancellation and barge-in."""

    @dataclass
    class Call:
        n: int
        system: list[str]
        messages: list[dict]
        tools: list[dict]
        final_system: str | None

        @property
        def last_user_text(self) -> str:
            for m in reversed(self.messages):
                if m["role"] == "user" and isinstance(m["content"], str):
                    return m["content"]
            return ""

        @property
        def has_tool_result(self) -> bool:
            m = self.messages[-1]
            return m["role"] == "user" and isinstance(m["content"], list) and any(
                isinstance(b, dict) and b.get("type") == "tool_result" for b in m["content"])

        @property
        def tool_result_json(self) -> dict:
            for b in self.messages[-1]["content"]:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    return json.loads(b["content"])
            return {}

        @property
        def user_specific(self) -> str:
            """Everything in the prompt that comes from the user's data (memories, history, turn note).
            The shared persona/KB prefix is excluded: it is identical for every user."""
            return "\n".join(self.system[1:]) + "\n" + "\n".join(
                m["content"] if isinstance(m["content"], str) else json.dumps(m["content"], default=str)
                for m in self.messages) + "\n" + (self.final_system or "")

        @property
        def full_prompt(self) -> str:
            return "\n".join(self.system) + "\n" + "\n".join(
                m["content"] if isinstance(m["content"], str) else json.dumps(m["content"], default=str)
                for m in self.messages) + "\n" + (self.final_system or "")

    def __init__(self, handler: Callable[["ScriptedLLM.Call"], Part | list[Part]],
                 json_handler: Callable[[str, str], dict] | None = None, delay: float = 0.0):
        self.handler, self.json_handler, self.delay = handler, json_handler, delay
        self.calls: list[ScriptedLLM.Call] = []
        self.json_calls: list[tuple[str, str]] = []

    async def stream(self, *, system, messages, tools, max_tokens, final_system=None, role="chat"):
        call = ScriptedLLM.Call(len(self.calls), system, list(messages), tools, final_system)
        self.calls.append(call)
        out = self.handler(call)
        parts = out if isinstance(out, list) else [out]
        content: list[dict] = []
        for p in parts:
            if isinstance(p, str):
                content.append({"type": "text", "text": p})
                words = re.findall(r"\S+\s*", p)
                for w in words:
                    if self.delay:
                        await asyncio.sleep(self.delay)
                    yield LLMEvent("text", text=w)
            else:
                _, name, inp = p
                tu = ToolUse(f"tu_{call.n}_{len(content)}", name, inp)
                content.append({"type": "tool_use", "id": tu.id, "name": name, "input": inp})
                yield LLMEvent("tool_use", tool=tu)
        has_tool = any(c["type"] == "tool_use" for c in content)
        yield LLMEvent("done", stop_reason="tool_use" if has_tool else "end_turn", assistant_content=content,
                       usage={"input": 0, "output": 0, "cache_read": 0})

    async def complete_json(self, *, system, user, max_tokens=500):
        self.json_calls.append((system, user))
        if self.json_handler is None:
            return {"ops": [], "terms": []}
        r = self.json_handler(system, user)
        if isinstance(r, Exception):
            raise r
        return r


# ---------------------------------------------------------------------------------------------
class OfflineLLM:
    """Rule-based stand-in so the UI and the call can be tried with no API key. It is deliberately
    simple and says so. It still goes through the real tool, guard, memory and actor code paths."""

    NOTE = "(offline demo mode)"

    async def stream(self, *, system, messages, tools, max_tokens, final_system=None, role="chat"):
        fs = final_system or ""
        lang = "hinglish" if "REPLY LANGUAGE: Hinglish" in fs else "hi" if "REPLY LANGUAGE: Hindi (Devanagari)" in fs else "en"
        last = messages[-1] if messages else {"role": "user", "content": ""}
        # tool result -> speak it
        if isinstance(last["content"], list):
            res = {}
            for b in last["content"]:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    res = json.loads(b["content"])
            text = self._after_tool(res, lang)
        else:
            text = self._reply(str(last["content"]), lang, tools)
            if isinstance(text, tuple):
                tu = ToolUse("offline_tu", text[1], text[2])
                yield LLMEvent("tool_use", tool=tu)
                yield LLMEvent("done", stop_reason="tool_use", assistant_content=[
                    {"type": "tool_use", "id": tu.id, "name": tu.name, "input": tu.input}])
                return
        for w in re.findall(r"\S+\s*", text):
            yield LLMEvent("text", text=w)
        yield LLMEvent("done", stop_reason="end_turn", assistant_content=[{"type": "text", "text": text}])

    def _after_tool(self, res: dict, lang: str) -> str:
        if "error" in res:
            return {"en": "I need the loan amount, the rate and how long you want it for. Can you tell me?",
                    "hinglish": "Mujhe loan ka amount, rate aur kitne time ke liye chahiye, yeh batao.",
                    "hi": "मुझे लोन की रकम, दर और अवधि बताइए।"}[lang]
        if res.get("needs_confirmation"):
            return {"en": "Let me check I heard that right. Is that correct?",
                    "hinglish": "Ek baar confirm kar loon, ye sahi hai na?",
                    "hi": "एक बार पक्का कर लूँ, मैंने सही सुना न?"}[lang]
        emi = res["emi"]
        return {"en": f"Your EMI will be about ₹{emi:,}.",
                "hinglish": f"Aapki EMI lagbhag ₹{emi:,} hogi.",
                "hi": f"आपकी EMI लगभग ₹{emi:,} होगी।"}[lang]

    def _reply(self, text: str, lang: str, tools):
        t = text.lower()
        ms = numbers.scan(text)
        amounts = [m.value for m in ms if m.kind == "amount"]
        pct = [m.value for m in ms if m.kind == "percent"]
        plain = [m.value for m in ms if m.kind == "plain"]
        if amounts and pct and plain and ("emi" in t or "loan" in t or "kist" in t):
            monthly = "mahin" in t or "month" in t and "per month" in t or "sekda" in t or "takka" in t
            years = "saal" in t or "year" in t or "साल" in text
            return ("tool", "calc_emi", {"principal": float(amounts[0]), "rate_percent": float(pct[0]),
                                          "rate_period": "per_month" if monthly else "per_year",
                                          "rate_basis": "flat" if "flat" in t else "reducing",
                                          "tenure_value": float(plain[-1]), "tenure_unit": "years" if years else "months"})
        if "bhool" in t or "forget" in t or "भूल" in t:
            return {"en": "Okay.", "hinglish": "Theek hai.", "hi": "ठीक है।"}[lang]
        return {"en": "I'm here. (offline demo mode: add an Anthropic key for real replies)",
                "hinglish": "Main yahin hoon. (offline demo mode: asli jawab ke liye Anthropic key daalo)",
                "hi": "मैं यहीं हूँ। (ऑफ़लाइन डेमो मोड)"}[lang]

    async def complete_json(self, *, system, user, max_tokens=500):
        return {"ops": [], "terms": []}


def have_credentials() -> bool:
    """An unset ANTHROPIC_API_KEY does not mean no credentials: `ant auth login` stores a profile."""
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    d = os.path.expanduser("~/.config/anthropic")
    return os.path.isdir(d) and any(os.scandir(d))        # an empty directory is not a login


def have_openai() -> bool:
    return bool(os.environ.get("OPENAI_API_KEY"))


def resolve_mode(s: Settings) -> str:
    if s.llm == "auto":
        return "anthropic" if have_credentials() else "openai" if have_openai() else "offline"
    return s.llm


DEFAULT_OPENAI_FALLBACK = "gpt-5.4-mini"   # a DIFFERENT model than the primary: when one model stalls (a 3-minute stall was seen on a call), the hedge lands on another


def active_model(s: Settings, mode: str | None = None) -> str:
    mode = mode or resolve_mode(s)
    return {"anthropic": s.model, "openai": s.openai_model}.get(mode, mode)


def make_llm(s: Settings) -> LLM:
    if resolve_mode(s) == "offline":
        return OfflineLLM()
    if resolve_mode(s) not in ("anthropic", "openai"):
        raise ValueError(f"unknown SARA_LLM={s.llm}")
    mode = resolve_mode(s)
    if mode == "openai":
        from .openai_llm import OpenAILLM
        primary: LLM = OpenAILLM(s)
        fb = DEFAULT_OPENAI_FALLBACK if not s.fallback_model else ("" if s.fallback_model.lower() in ("none", "off") else s.fallback_model)
        fallback = (lambda: OpenAILLM(s, model=fb)) if fb and fb != s.openai_model else None
    else:
        primary = AnthropicLLM(s)
        fb = "" if s.fallback_model.lower() in ("none", "off") else s.fallback_model
        fallback = (lambda: AnthropicLLM(s.with_(model=fb))) if fb and fb != s.model else None
    if not s.resilient:
        return primary
    from .resilient import ResilientLLM
    return ResilientLLM([primary] + ([fallback()] if fallback else []), s)
