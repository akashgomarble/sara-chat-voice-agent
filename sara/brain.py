"""brain.run_turn: the ONE function that produces a Sara reply, for chat and for voice.

    forget fast-path -> language -> prompt_view() -> LLM stream (+ calc_emi tool loop) -> guard -> result

It does not persist Sara's reply and does not decide when a turn starts. The actor (chat) and the
voice processor own that, because *when a reply counts as said* differs per channel: a chat reply
exists once committed; a voice reply exists only as far as it was actually spoken.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal as D
from typing import Awaitable, Callable

from . import emi as emi_mod
from . import guard as G
from . import lang as L
from . import memory as M
from . import numbers
from . import persona
from . import prompt as P
from . import templates as T
from .config import Settings
from .kb import KnowledgeBase
from .llm import LLM, TRUNCATED, LLMError, StreamBroken, active_model
from .store import Event, Store

log = logging.getLogger("sara.brain")
OnSentence = Callable[[str], Awaitable[None]]
OnEvent = Callable[[str, dict], None]

_AFFIRM = re.compile(r"^\W*(yes|yeah|yep|yup|correct|right|sahi|sahi hai|haan|haanji|haan ji|han|ha|ji|ji haan|theek|thik|theek hai|bilkul|exactly|हाँ|हां|हा|सही|ठीक|जी|बिल्कुल|बिलकुल)(?=\W|$)", re.I)
# NOTE: not `\b` after the group. In Python `\b` never falls after a Devanagari combining mark (हाँ, हां, सही), so every Hindi
# "yes" from the speech recogniser failed and the EMI read-back loop never completed. Found with a real model.
_NEGATE = re.compile(r"(?<!\w)(nahi|nahin|nhi|no|not|galat|wrong|lekin|but|magar|नहीं|नही|गलत|लेकिन|मगर)(?!\w)", re.I)


def _is_confirmation(text: str, key: dict) -> bool:
    """A yes that adds nothing new. "haan lekin saat lakh" and "haan, rate galat hai" are corrections, not confirmations."""
    if not _AFFIRM.match(text) or _NEGATE.search(text):
        return False
    known = {D(key["p"]), D(key["r"]), D(key["t"])}
    return all(numbers.approx_in(n, known) for n in numbers.number_set(text))
_SENT_END = re.compile(r"^(.*?[.!?।]+)\s+(?=\S)", re.S)
MAX_TOOL_ROUNDS = 3
_ZERO_RATE = re.compile(r"interest[-\s]?free|zero[-\s]?(?:interest|percent|%)|no[-\s]interest|without interest|\b0\s*%|bina\s+(?:byaaj|byaj|interest)|"
                        r"(?:byaaj|byaj|interest)\s+(?:nahi|nahin|zero)|ब्याज\s*(?:नहीं|मुक्त)|बिना\s*ब्याज|शून्य", re.I)
_GENDER_SLIPS = {"masculine_self_reference", "feminine_self_reference"}
_FLAT = re.compile(r"(?<!\w)(flat|फ्लैट|फ़्लैट)(?!\w)", re.I)


@dataclass
class TurnResult:
    text: str = ""
    sentences: list[str] = field(default_factory=list)
    fallback: bool = False
    regenerated: int = 0
    violations: list[str] = field(default_factory=list)
    tool_calls: list[dict] = field(default_factory=list)
    emi: int | None = None
    forgot: dict | None = None
    trace: dict = field(default_factory=dict)
    stop_reason: str = ""
    faults: list[str] = field(default_factory=list)   # things that went wrong and were handled: retry, hedge, truncated, stream_broken, tool_error...
    degraded: bool = False                            # the user got a recovery/error line instead of the answer


def _drop_fragment(text: str) -> str:
    """Keep only complete sentences: a reply cut off by max_tokens must not end mid-word."""
    t = text.rstrip()
    if t and t[-1] in ".!?।":
        return t
    ends = list(re.finditer(r"[.!?।](?=\s|$)", t))
    return t[:ends[-1].end()].strip() if ends else ""


def _collect_numbers(obj, out: set[D]) -> None:
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        out.add(D(str(obj)).normalize())
    elif isinstance(obj, dict):
        for v in obj.values():
            _collect_numbers(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _collect_numbers(v, out)


class Brain:
    def __init__(self, settings: Settings, store: Store, llm: LLM, kb: KnowledgeBase,
                 clock: Callable[[], datetime] = datetime.now):
        self.s, self.store, self.llm, self.kb, self.clock = settings, store, llm, kb, clock
        self._mem_locks: dict[str, asyncio.Lock] = {}

    def mem_lock(self, user_id: str) -> asyncio.Lock:
        """Serialises forget and memory extraction per user, so an extraction can never re-add a
        fact a forget just removed."""
        return self._mem_locks.setdefault(user_id, asyncio.Lock())

    # ---- language -----------------------------------------------------------------
    def lang_state(self, user_id: str) -> L.LangState:
        st = self.store.get_state(user_id)
        return L.LangState(pref=st["lang_pref"], cand=st["lang_cand"], streak=st["lang_streak"], script=st["script"])

    def _save_lang(self, user_id: str, st: L.LangState) -> None:
        self.store.set_lang(user_id, st.pref, st.cand, st.streak, st.script)

    # ---- tools ----------------------------------------------------------------------
    def _tool_calc_emi(self, user_id: str, args: dict, user_events: list[Event]) -> dict:
        try:
            p, r, tv = D(str(args["principal"])), D(str(args["rate_percent"])), D(str(args["tenure_value"]))
            period, basis, unit = args["rate_period"], args["rate_basis"], args["tenure_unit"]
        except Exception:
            need = ("principal", "rate_percent", "rate_period", "rate_basis", "tenure_value", "tenure_unit")
            absent = [k for k in need if not isinstance(args, dict) or k not in args]
            return {"error": "calc_emi arguments were invalid"
                             + (f" (missing: {', '.join(absent)})" if absent else " (a number could not be read)")
                             + ". Call it again with principal, rate_percent, rate_period (per_year|per_month), "
                               "rate_basis (reducing|flat), tenure_value and tenure_unit (years|months), or ask the user for what is missing."}

        said: set[D] = set()
        voice_said: set[D] = set()
        chat_said: set[D] = set()
        for e in user_events:
            ns = numbers.number_set(e.text)
            said |= ns
            (voice_said if e.channel == "voice" else chat_said).update(ns)

        def ok(v: D, alts: tuple[D, ...] = ()) -> bool:
            return numbers.approx_in(v, said) or any(numbers.approx_in(a, said) for a in alts)

        if basis == "flat" and not any(_FLAT.search(e.text) for e in user_events):
            # a flat rate quotes interest on the ORIGINAL amount for the whole term: a very different (higher) cost. The model
            # may not assume it; only the user can say it. (gpt-4.1-mini assumed it and answered 12,333 instead of 10,574.)
            return {"error": "The user never said the rate is flat. Call calc_emi again now with rate_basis='reducing' (the normal case), "
                             "give the EMI, and say in a few words that you assumed a reducing-balance rate and that a flat rate would cost more."}

        if r == 0 and any(_ZERO_RATE.search(e.text) for e in user_events):
            said.add(D(0))                      # "interest-free", "bina byaaj": a rate of 0 the user said in words
        missing = []
        if not ok(p):
            missing.append("loan amount")
        if not ok(r, (r / 12, r * 12)):
            missing.append("interest rate")
        if not ok(tv, (tv / 12, tv * 12)):
            missing.append("tenure")
        if missing:
            return {"error": "These values are not numbers the user has said: " + ", ".join(missing)
                             + ". Do not guess. Ask the user for exactly these.", "missing": missing}

        # A number that exists only because speech-to-text heard it must be read back before it is used.
        def voice_only(v: D, alts: tuple[D, ...] = ()) -> bool:
            vals = (v, *alts)
            return any(numbers.approx_in(x, voice_said) for x in vals) and not any(numbers.approx_in(x, chat_said) for x in vals)

        if voice_only(p) or voice_only(r, (r / 12, r * 12)) or voice_only(tv, (tv / 12, tv * 12)):
            key = {"p": str(p.normalize()), "r": str(r.normalize()), "per": period, "b": basis, "t": str(tv.normalize()), "u": unit}
            pending = self.store.get_pending_confirm(user_id)
            last_user = user_events[-1].text if user_events else ""
            if pending == key and _is_confirmation(last_user, key):
                self.store.clear_pending_confirm(user_id)
            else:
                self.store.set_pending_confirm(user_id, key)
                return {"needs_confirmation": True,
                        "read_back": {"amount": int(p), "rate_percent": float(r), "rate_period": period,
                                      "rate_basis": basis, "tenure_value": float(tv), "tenure_unit": unit},
                        "instruction": "These numbers came from speech recognition. Read them back in one short sentence and ask if they are right. "
                                       "Do not state an EMI yet. When the user confirms, call calc_emi again with the same values."}
        try:
            res = emi_mod.compute_for_tool(p, r, period, basis, tv, unit)
        except emi_mod.EmiInputError as e:
            return {"error": str(e)}
        res["figures_for_reply"] = {
            "emi": emi_mod.inr(res["emi"]), "total_paid": emi_mod.inr(res["total_paid"]),
            "total_interest": emi_mod.inr(res["total_interest"]),
            "effective_yearly_rate": f"{res['effective_annual_rate_percent']}%",
        }
        return res

    def _run_tool(self, user_id: str, tu, user_events: list[Event], res: "TurnResult") -> dict:
        """A tool problem is information for the model, never a crash: say what was wrong and let it continue."""
        if tu.name != "calc_emi":
            res.faults.append("unknown_tool")
            return {"error": f"There is no tool called '{tu.name}'. The only tool is calc_emi. "
                             "Answer in plain words without a tool, or call calc_emi with its documented arguments."}
        try:
            out = self._tool_calc_emi(user_id, tu.input, user_events)
        except Exception:
            log.exception("calc_emi crashed")
            res.faults.append("tool_crash")
            return {"error": "calc_emi failed internally. Do not state any EMI figure. Tell the user briefly that you "
                             "could not work it out and ask them to repeat the loan amount, rate and tenure."}
        if "error" in out:
            res.faults.append("tool_error")
        return out

    # ---- one turn ---------------------------------------------------------------------
    async def run_turn(self, user_id: str, channel: str, new_events: list[Event], *, call_id: str | None = None,
                       on_sentence: OnSentence | None = None, on_event: OnEvent | None = None,
                       regenerate: bool = True) -> TurnResult:
        s = self.s
        t0 = time.perf_counter()
        res = TurnResult()
        tr: dict = {"channel": channel, "kb_version": self.kb.version}
        res.trace = tr
        now = self.clock()

        # 1. language (sticky, hysteresis)
        st = self.lang_state(user_id)
        gender = self.store.get_profile(user_id).persona_gender          # how Sara speaks for this profile (female / male)
        tr["persona_gender"] = gender
        tr["model"] = (s.openai_voice_model if channel == "voice" and getattr(s, "openai_voice_model", "") and active_model(s) == s.openai_model else active_model(s))
        for e in new_events:
            st.update(e.text, s.lang_switch_streak, voice=(e.channel == "voice"))
        self._save_lang(user_id, st)
        tr["lang"], tr["script"] = st.reply_lang, st.reply_script

        # 2. forget fast path: runs BEFORE anything is read into a prompt
        forget_evs = [e for e in new_events if M.is_forget_request(e.text)]
        note = None
        if forget_evs:
            async with self.mem_lock(user_id):
                res.forgot = await M.forget_flow(self.llm, self.store, user_id, " / ".join(e.text for e in forget_evs),
                                                 [e.id for e in forget_evs], thread_id=forget_evs[0].thread_id)
            tr["forgot"] = {"terms_n": len(res.forgot["terms"]), "leaks": len(res.forgot["leaks"])}
            if res.forgot["pure"] and len(forget_evs) == len(new_events):
                text = T.line("forgot", st.reply_lang, st.reply_script, gender)      # deterministic: nothing to leak
                res.text, res.sentences = text, [text]
                if on_sentence:
                    await on_sentence(text)
                tr["total_ms"] = (time.perf_counter() - t0) * 1000
                return res
            note = ("[system note: the user also asked you to forget something and it has been removed from your memory. "
                    "Confirm in one short clause that it is forgotten, without saying what it was.]")

        # 3. prompt: the only read path is store.prompt_view(). Context = THIS thread's history up to the message that triggered the turn
        #    (+ the user's memories unless the thread has memory off). Nothing from another thread can get in.
        tid = new_events[0].thread_id if new_events else None
        upto = max((e.id for e in new_events), default=None)
        tr["thread_id"] = tid
        tr["message_ids"] = [e.message_id for e in new_events]
        view = self.store.prompt_view(user_id, s.history_events, thread_id=tid, upto_event_id=upto)
        last_contact = self._prev_contact(user_id, new_events)
        pr = P.build(s, self.kb, view, st, channel, now=now, last_contact=last_contact, user_note=note, gender=gender)
        user_events = [e for e in view.events if e.role == "user"]
        grounded: set[D] = set()
        for e in user_events:
            grounded |= numbers.number_set(e.text)
        for m in view.memories:
            grounded |= numbers.number_set(f"{m.key} {m.value}")
        tr["prompt_ms"] = (time.perf_counter() - t0) * 1000

        n_max = s.max_sentences_voice if channel == "voice" else s.max_sentences_chat
        ctx = G.GuardContext(today=now.date(), allowed=self.kb.allowed(now.date()), grounded=grounded,
                             expected_script=st.reply_script, max_sentences=n_max,
                             strict_numbers=True, persona_gender=gender)

        # 4. generate (+ guard / regenerate for chat; per-sentence guard for voice)
        extra_note = ""
        attempts = 1 if (channel == "voice" or not regenerate) else 2
        text = ""
        mt = s.max_tokens
        for attempt in range(attempts):
            ctx.emi_expected = None
            gen = await self._generate(user_id, pr, ctx, user_events, channel, on_sentence, on_event, extra_note, t0, tr, res, mt=mt)
            text = gen
            if channel == "voice":
                break
            if res.degraded:                                 # a fixed recovery line: nothing to check or regenerate
                res.violations = []
                break
            cut = res.stop_reason in TRUNCATED
            viol = list(G.check(text, ctx).violations) + (["truncated"] if cut else [])
            if not viol:
                res.violations = []
                break
            res.violations = viol
            if attempt + 1 < attempts:
                res.regenerated += 1
                extra_note = G.corrective_note(viol, n_max)
                if cut:
                    mt = s.max_tokens * 2                    # thinking tokens count against the budget: give headroom

        if channel == "voice":
            res.sentences = res.sentences or ([text] if text else [])
            res.text = " ".join(res.sentences)
            if ctx.emi_expected is not None and not any(
                    m.kind == "amount" and m.value == D(ctx.emi_expected) for m in numbers.scan(res.text)):
                res.violations.append(f"emi_figure_missing:{ctx.emi_expected}")
        else:
            if res.violations:
                text = self._repair(text, res, ctx, st)
            res.text = text
            res.sentences = G.sentences(text)
            if on_sentence:
                for snt in res.sentences:
                    await on_sentence(snt)
        res.emi = ctx.emi_expected
        tr["total_ms"] = (time.perf_counter() - t0) * 1000
        tr.update(regenerated=res.regenerated, violations=res.violations, fallback=res.fallback, tools=[t["name"] for t in res.tool_calls],
                  faults=list(res.faults), degraded=res.degraded)
        return res

    def _prev_contact(self, user_id: str, new_events: list[Event]) -> float | None:
        """Time of the last user event BEFORE this batch (for 'it has been N days')."""
        first = min((e.id for e in new_events), default=None)
        if first is None:
            return None
        tid = next((e.thread_id for e in new_events if e.thread_id), None)
        prior = [e for e in self.store.events(user_id, thread_id=tid) if e.role == "user" and e.id < first and not e.archived]
        return prior[-1].ts if prior else None          # within THIS thread: a fresh thread has no "it has been N days"

    def _repair(self, text: str, res: TurnResult, ctx: G.GuardContext, st: L.LangState) -> str:
        """Second failure: fix what can be fixed mechanically, otherwise say the honest fallback."""
        fixable = {"too_long", "markdown", "foreign_script"}
        keys = {v.split(":")[0] for v in res.violations}
        if "truncated" in keys:                              # cut off by max_tokens twice: keep only the complete sentences
            text = _drop_fragment(text)
            keys.discard("truncated")
            res.violations = [v for v in res.violations if v != "truncated"]
            if not text.strip():
                res.fallback = res.degraded = True
                return T.line("error", st.reply_lang, st.reply_script, ctx.persona_gender)
            if not keys:
                return text
        if keys <= fixable | _GENDER_SLIPS:
            t = persona.repair(text, ctx.persona_gender) if keys & _GENDER_SLIPS else text
            t = G.strip_foreign_script(re.sub(r"\*\*|__|`", "", t))
            t = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", t, flags=re.M)
            t = G.trim_to_sentences(re.sub(r"\s*\n+\s*", " ", t), ctx.max_sentences)
            if G.check(t, ctx).ok:
                res.violations = []
                return t
        res.fallback = True
        name = "unverified" if any(v.startswith("unsupported_") or v.startswith("emi_figure") for v in res.violations) else "error"
        return T.line(name, st.reply_lang, st.reply_script, ctx.persona_gender)

    def _note_llm(self, meta: dict, tr: dict, res: TurnResult) -> None:
        tr.setdefault("llm_rounds", []).append(meta)
        if meta.get("hedged"):
            res.faults.append("hedge")
        elif meta.get("attempts", 1) > 1:
            res.faults.append("retry")
        if meta.get("fallback_used"):
            res.faults.append("fallback_model")

    async def _generate(self, user_id, pr: P.Prompt, ctx: G.GuardContext, user_events, channel, on_sentence, on_event,
                        extra_note, t0, tr, res: TurnResult, mt: int | None = None) -> str:
        messages = list(pr.messages)
        gender = ctx.persona_gender
        final = pr.final_system + (" " + extra_note if extra_note else "")
        mt = mt or self.s.max_tokens
        voice = channel == "voice" and on_sentence is not None
        buf, emitted, stop_voice = "", 0, False
        final_text = ""
        broke_retries = trunc_retries = rounds = 0

        async def emit(sentence: str) -> bool:
            """Voice: guard one sentence, then speak it. Returns False to stop generation."""
            nonlocal emitted
            sentence = sentence.strip()
            if not sentence:
                return True
            gr = G.check_sentence(sentence, ctx)
            if not gr.ok and set(gr.violations) <= _GENDER_SLIPS:
                fixed = persona.repair(sentence, ctx.persona_gender)       # e.g. the profile just switched and history still has the other grammar
                if G.check_sentence(fixed, ctx).ok:
                    res.faults.append("gender_repaired")
                    sentence, gr = fixed, G.check_sentence(fixed, ctx)
            if not gr.ok and set(gr.violations) == {"foreign_script"}:
                res.faults.append("foreign_script_dropped")      # an otherwise fine sentence with a stray-script word: skip it, keep talking
                return True
            if not gr.ok:
                res.violations += gr.violations
                res.fallback = True
                safe = T.line("unverified", tr["lang"], tr["script"], gender)
                res.sentences.append(safe)
                await on_sentence(safe)
                return False
            res.sentences.append(sentence)
            if "first_sentence_ms" not in tr:
                tr["first_sentence_ms"] = (time.perf_counter() - t0) * 1000
            await on_sentence(sentence)
            emitted += 1
            return emitted < self.s.max_sentences_voice

        async def say_line(name: str) -> str:
            """A fixed recovery line: the user always hears/sees something honest, never silence."""
            res.degraded = True
            res.fallback = True
            line = T.line(name, tr["lang"], tr["script"], gender)
            if voice:
                res.sentences.append(line)
                await on_sentence(line)
                return " ".join(res.sentences)
            return line

        while rounds <= MAX_TOOL_ROUNDS:
            collected, tool_uses, done = "", [], None
            broken: StreamBroken | None = None
            agen = self.llm.stream(system=pr.system, messages=messages, tools=[P.CALC_EMI_TOOL], max_tokens=mt,
                                   final_system=final, role=channel)
            try:
                async for ev in agen:
                    if ev.kind == "text":
                        if "first_token_ms" not in tr:
                            tr["first_token_ms"] = (time.perf_counter() - t0) * 1000
                            if on_event:
                                on_event("first_token", {})
                        collected += ev.text
                        if voice:
                            buf += ev.text
                            while (m := _SENT_END.match(buf)):
                                buf = buf[m.end():]
                                if not await emit(m.group(1)):
                                    stop_voice = True
                                    break
                            if stop_voice:
                                break
                    elif ev.kind == "tool_use":
                        tool_uses.append(ev.tool)
                    elif ev.kind == "done":
                        done = ev
            except StreamBroken as e:                    # died AFTER output began; LLMUnavailable (before) propagates
                broken = e
            finally:
                await agen.aclose()                       # cancels the model request too (barge-in, restarts)
            if stop_voice:
                return " ".join(res.sentences)

            if broken is not None:
                res.faults.append("stream_broken")
                log.warning("stream broke mid-reply: %s", broken)
                if emitted == 0 and broke_retries < 1:    # nothing reached the user yet: one clean retry of this round
                    broke_retries += 1
                    buf = ""
                    continue
                return await say_line("trailed" if (voice and emitted > 0) else "error")

            truncated = done is not None and done.stop_reason in TRUNCATED
            if done is not None:
                res.stop_reason = done.stop_reason
                if done.usage:
                    tr["usage"] = done.usage
                if done.meta:
                    self._note_llm(done.meta, tr, res)
            if done is not None and done.stop_reason == "refusal":
                res.fallback = True
                return T.line("refusal", tr["lang"], tr["script"], gender)

            if truncated:
                res.faults.append("truncated")
                tool_uses = []                             # a cut-off tool call cannot be trusted
                if voice:
                    buf = ""                               # never speak a half sentence
                    if emitted == 0:
                        if trunc_retries < 1:              # thinking can eat the token budget: retry once with headroom
                            trunc_retries += 1
                            mt *= 2
                            continue
                        return await say_line("error")

            if tool_uses and rounds < MAX_TOOL_ROUNDS:
                if on_event:
                    on_event("tool_start", {"names": [t.name for t in tool_uses]})
                messages.append({"role": "assistant", "content": done.assistant_content})
                results = []
                for tu in tool_uses:
                    t1 = time.perf_counter()
                    out = self._run_tool(user_id, tu, user_events, res)
                    res.tool_calls.append({"name": tu.name, "input": tu.input, "output_keys": sorted(out.keys()),
                                           "output": out if len(json.dumps(out, default=str)) < 4000 else None,
                                           "ms": (time.perf_counter() - t1) * 1000})
                    if "error" not in out and not out.get("needs_confirmation"):
                        ctx.emi_expected = out.get("emi")
                    _collect_numbers({k: v for k, v in out.items() if k != "read_back"}, ctx.grounded)
                    if out.get("read_back"):
                        _collect_numbers(out["read_back"], ctx.grounded)
                    results.append({"type": "tool_result", "tool_use_id": tu.id, "content": json.dumps(out, ensure_ascii=False),
                                    "is_error": "error" in out})
                messages.append({"role": "user", "content": results})
                if on_event:
                    on_event("tool_end", {})
                collected = ""
                rounds += 1
                continue
            final_text = collected
            break

        if voice:
            if buf.strip():
                await emit(buf)
            if not res.sentences:                          # the model produced nothing speakable: never leave the line silent
                res.faults.append("empty")
                return await say_line("error")
            return " ".join(res.sentences)
        return final_text.strip()
