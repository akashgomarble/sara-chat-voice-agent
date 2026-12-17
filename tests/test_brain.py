from __future__ import annotations

import asyncio

import pytest

from .helpers import emi_handler, json_router


def user_event(env, text, channel="chat", uid="u1"):
    eid = env.store.add_event(uid, channel, "user", text)
    return env.store.get_event(eid)


async def turn(env, text, channel="chat", on_sentence=None, **kw):
    ev = user_event(env, text, channel)
    return await env.brain.run_turn("u1", channel, [ev], on_sentence=on_sentence, **kw)


# ---------------------------------------------------------------------------------------------- EMI
async def test_emi_goes_through_tool_and_reply_states_exact_figure(make_env):
    env = make_env(emi_handler())
    r = await turn(env, "Mujhe 5 lakh ka loan chahiye 12% pe 3 saal ke liye, EMI kitni hogi?")
    assert "₹16,607" in r.text and not r.fallback and r.regenerated == 0
    assert [t["name"] for t in r.tool_calls] == ["calc_emi"] and r.emi == 16607


async def test_tool_rejects_numbers_the_user_never_said(make_env):
    env = make_env(emi_handler(principal=600000))                    # model "assumes" 6 lakh
    r = await turn(env, "Loan 5 lakh 12% 3 saal, EMI?")
    out = env.llm.calls[1].tool_result_json
    assert "loan amount" in out["error"] and r.emi is None and "₹" not in r.text


async def test_tool_rejects_rate_the_user_never_gave(make_env):
    env = make_env(emi_handler(rate=11))
    r = await turn(env, "I want a loan of 5 lakh for 3 years, what will the EMI be?")
    assert "interest rate" in env.llm.calls[1].tool_result_json["error"] and r.emi is None


async def test_informal_monthly_rate_is_understood(make_env):
    env = make_env(emi_handler(principal=200000, rate=1.5, period="per_month", tv=2, unit="years"))
    r = await turn(env, "2 lakh ka loan hai, 1.5 percent mahina, 2 saal")
    assert env.llm.calls[1].tool_result_json["effective_annual_rate_percent"] == 18.0 and r.emi == 9985


async def test_flat_rate_reports_real_yearly_cost(make_env):
    env = make_env(emi_handler(principal=100000, rate=12, basis="flat", tv=1, unit="years",
                               reply=lambda o: f"Flat 12% ka matlab asli kharcha {o['figures_for_reply']['effective_yearly_rate']} saal ka hai, EMI {o['figures_for_reply']['emi']}."))
    r = await turn(env, "Ek dukaandar 1 lakh de raha hai, 12 percent flat, 1 saal ke liye")
    assert "21.5%" in r.text and not r.fallback


async def test_model_cannot_state_a_different_emi_than_the_tool(make_env):
    calls = {"n": 0}

    def h(call):
        if not call.has_tool_result:
            if "rejected" in (call.final_system or ""):
                return ("tool", "calc_emi", dict(principal=500000, rate_percent=12, rate_period="per_year", rate_basis="reducing", tenure_value=3, tenure_unit="years"))
            return ("tool", "calc_emi", dict(principal=500000, rate_percent=12, rate_period="per_year", rate_basis="reducing", tenure_value=3, tenure_unit="years"))
        calls["n"] += 1
        return "Your EMI will be ₹17,250 a month." if calls["n"] == 1 else f"Your EMI will be {call.tool_result_json['figures_for_reply']['emi']} a month."

    env = make_env(h)
    r = await turn(env, "5 lakh loan at 12% for 3 years, EMI?")
    assert r.regenerated == 1 and "₹16,607" in r.text and "17,250" not in r.text and not r.fallback


# ----------------------------------------------------------------------------- guard + regenerate
async def test_invented_rate_never_reaches_the_user(make_env):
    env = make_env(lambda call: "The repo rate is 7.25% right now, so loans are getting costlier.")
    r = await turn(env, "what is the repo rate?")
    assert "7.25" not in r.text and r.fallback and r.regenerated == 1
    assert "don't have a verified figure" in r.text


async def test_regenerates_once_with_corrective_note_then_passes(make_env):
    def h(call):
        return ("The repo rate is 6.00% as of 4 Dec 2026, so loans are going up."
                if "rejected" in (call.final_system or "") else "The repo rate is 6.75% today.")
    env = make_env(h)
    r = await turn(env, "what is the repo rate?")
    assert r.regenerated == 1 and "6.00%" in r.text and not r.fallback
    assert "percentage" in env.llm.calls[1].final_system


async def test_ca_brush_off_is_rewritten(make_env):
    def h(call):
        return ("GSTR-3B is due on the 20th of next month for monthly filers." if "rejected" in (call.final_system or "")
                else "You should ask your CA about the due date.")
    r = await turn(make_env(h), "when is GSTR-3B due?")
    assert "CA" not in r.text and "20th" in r.text


async def test_too_long_reply_is_trimmed_after_second_failure(make_env):
    r = await turn(make_env(lambda c: "One thing. Two things. Three things. Four things. Five things."), "tell me about my day")
    assert len(r.sentences) == 3 and not r.fallback


async def test_wrong_script_gets_a_neutral_error_not_an_unverified_claim(make_env):
    r = await turn(make_env(lambda c: "मैं यहाँ हूँ।"), "hello there how are you")          # user wrote Latin, model answered Devanagari
    assert r.fallback and "lost the thread" in r.text


async def test_unkeepable_promise_blocked(make_env):
    def h(call):
        return "Okay, noted." if "rejected" in (call.final_system or "") else "I'll remind you on the 20th."
    assert "remind" not in (await turn(make_env(h), "GST due soon?")).text


# --------------------------------------------------------------------------------------- language
async def test_directive_mirrors_hinglish_and_devanagari(make_env):
    env = make_env(lambda c: "Theek hai.")
    await turn(env, "bhai kya haal hai aaj dukaan pe")
    assert "REPLY LANGUAGE: Hinglish" in env.llm.calls[0].final_system
    env2 = make_env(lambda c: "ठीक है।")
    await turn(env2, "मेरी दुकान आज बहुत अच्छी चली")
    assert "Hindi (Devanagari)" in env2.llm.calls[0].final_system


async def test_one_english_message_does_not_flip_language(make_env):
    env = make_env(lambda c: "Theek hai.")
    await turn(env, "bhai kya haal hai aaj dukaan pe")
    await turn(env, "what is the GST rate on shoes please")
    assert "REPLY LANGUAGE: Hinglish" in env.llm.calls[-1].final_system


# ---------------------------------------------------------------------------------------- forget
async def test_forget_is_deterministic_and_never_calls_the_model(make_env):
    env = make_env(lambda c: "should not be called",
                   json_handler=json_router(plan=lambda s, u: {"terms": ["shaadi", "wedding", "शादी"], "memory_ids": [], "event_ids": []}))
    e1 = env.store.add_event("u1", "chat", "user", "meri beti ki shaadi march mein hai")
    env.store.add_memory("u1", "daughter_wedding", "daughter's wedding (shaadi) in March", source_event_id=e1)
    r = await turn(env, "woh shaadi wali baat bhool jao")
    assert r.text == "Ho gaya, maine woh bhula diya." and env.llm.calls == []
    pv = env.store.prompt_view("u1")
    assert not pv.memories and not any("shaadi" in e.text for e in pv.events)


async def test_forget_with_a_question_still_leaks_nothing_into_the_prompt(make_env):
    env = make_env(lambda c: "Theek hai, bhool gayi. EMI ki baat karein?",
                   json_handler=json_router(plan=lambda s, u: {"terms": ["secretloan"], "memory_ids": [], "event_ids": []}))
    env.store.add_event("u1", "chat", "user", "mera secretloan 3 lakh ka hai")
    ev = user_event(env, "secretloan bhool jao aur batao GST kab bharna hai")
    r = await env.brain.run_turn("u1", "chat", [ev])
    assert "secretloan" not in env.llm.calls[0].user_specific


async def test_forget_falls_back_to_heuristic_when_planner_fails(make_env):
    env = make_env(lambda c: "x", json_handler=lambda s, u: RuntimeError("boom"))
    env.store.add_event("u1", "chat", "user", "mera cousin ka naam Ramesh hai")
    r = await turn(env, "Ramesh wali baat bhool jao")
    assert "Ramesh" not in " ".join(e.text for e in env.store.prompt_view("u1").events)


async def test_forget_that_with_no_object_targets_previous_message(make_env):
    env = make_env(lambda c: "x", json_handler=lambda s, u: RuntimeError("boom"))
    env.store.add_event("u1", "chat", "user", "I owe my brother-in-law 2 lakh")
    await turn(env, "forget that please")
    assert not any("brother" in e.text for e in env.store.prompt_view("u1").events)


# ------------------------------------------------------------------------------------- prompt contents
async def test_prompt_has_kb_memories_and_honesty_list_and_ends_on_user(make_env):
    env = make_env(lambda c: "Theek hai.")
    env.store.add_memory("u1", "shop", "sells sarees in Indore", channel="chat")
    await turn(env, "kal kitni sale hui yaad nahi")
    c = env.llm.calls[0]
    assert "sells sarees in Indore" in c.system[1] and "VERIFIED FACTS" in c.system[0] and "NO VERIFIED FIGURE" in c.system[0]
    assert c.messages[-1]["role"] == "user" and c.tools[0]["name"] == "calc_emi"


async def test_prompt_never_ends_on_assistant_even_after_redaction(make_env):
    env = make_env(lambda c: "Theek hai.")
    env.store.add_event("u1", "chat", "user", "secret")
    env.store.add_event("u1", "chat", "sara", "ok")
    env.store.forget("u1", ["secret"])
    ev = user_event(env, "aur batao")
    env.store.forget("u1", ["aur batao"], event_ids=[ev.id])
    await env.brain.run_turn("u1", "chat", [ev])
    assert env.llm.calls[0].messages[-1]["role"] == "user"


async def test_past_event_memory_asks_how_it_went(make_env):
    env = make_env(lambda c: "Theek hai.")
    env.store.add_memory("u1", "daughter_wedding", "daughter's wedding", event_date="2026-12-01")
    await turn(env, "hello kaise ho aap")
    assert "has passed: ask how it went" in env.llm.calls[0].system[1]


# ------------------------------------------------------------------------------------------- voice
async def test_voice_streams_sentences_and_stops_at_voice_limit(make_env):
    said = []

    async def on(s): said.append(s)
    env = make_env(lambda c: "Haan ji. EMI ₹16,607 hogi? Pehle batao. Aur ek baat.", )
    env.store.add_event("u1", "voice", "user", "5 lakh 12 percent")
    r = await turn(env, "ji boliye", "voice", on_sentence=on)
    assert said == ["Haan ji.", "EMI ₹16,607 hogi?"] or len(said) == 2


async def test_voice_invented_number_is_replaced_by_safe_line_and_generation_stops(make_env):
    said = []

    async def on(s): said.append(s)
    env = make_env(lambda c: "Haan ji. Repo rate abhi 7.25% hai. Aur kuch?")
    r = await turn(env, "repo rate kya hai", "voice", on_sentence=on)
    assert said[0] == "Haan ji." and "7.25" not in " ".join(said) and r.fallback


async def test_voice_numbers_from_speech_are_read_back_before_use(make_env):
    env = make_env(emi_handler())
    env.store.add_event("u1", "voice", "user", "paanch lakh ka loan barah percent teen saal")
    ev = user_event(env, "EMI kitni hogi", "voice")
    said = []

    async def on(s): said.append(s)
    r1 = await env.brain.run_turn("u1", "voice", [ev], on_sentence=on)
    assert env.llm.calls[1].tool_result_json.get("needs_confirmation") and r1.emi is None
    ev2 = user_event(env, "haan sahi hai", "voice")
    r2 = await env.brain.run_turn("u1", "voice", [ev2], on_sentence=on)
    assert r2.emi == 16607 and "16,607" in " ".join(said)


async def test_typed_numbers_need_no_readback(make_env):
    env = make_env(emi_handler())
    r = await turn(env, "5 lakh loan 12% 3 saal EMI?")
    assert r.emi == 16607 and not env.llm.calls[1].tool_result_json.get("needs_confirmation")


async def test_trace_records_stages(make_env):
    env = make_env(lambda c: "Theek hai.")
    r = await turn(env, "hello kaise ho aap")
    assert {"prompt_ms", "first_token_ms", "total_ms", "lang", "kb_version"} <= set(r.trace)


# ---- found with a real model: Hindi "yes" from speech-to-text never confirmed, so the EMI read-back looped forever ----
import pytest as _pytest

from sara.brain import _is_confirmation

_KEY = {"p": "500000", "r": "12", "t": "3"}


@_pytest.mark.parametrize("text", ["हाँ जी, सही है।", "हां", "जी", "सही है", "ठीक है", "बिल्कुल", "haan bilkul sahi", "yes", "हाँ जी, 5 लाख 12% 3 साल सही है"])
def test_real_confirmations_in_both_scripts(text):
    assert _is_confirmation(text, _KEY)


@_pytest.mark.parametrize("text", ["नहीं, 7 लाख", "haan lekin saat lakh", "haan, 7 lakh", "हाँ पर रेट गलत है", "nahi", "जी नहीं", "haan galat hai", "kya?"])
def test_corrections_and_denials_are_not_confirmations(text):
    assert not _is_confirmation(text, _KEY)


async def test_devanagari_yes_completes_the_voice_readback(make_env):
    env = make_env(emi_handler())
    env.store.add_event("u1", "voice", "user", "मुझे 5,00,000 का loan चाहिए, 12% पे 3 साल के लिए")
    said = []

    async def on(s): said.append(s)
    r1 = await env.brain.run_turn("u1", "voice", [user_event(env, "EMI कितनी होगी?", "voice")], on_sentence=on)
    assert env.llm.calls[1].tool_result_json.get("needs_confirmation") and r1.emi is None
    r2 = await env.brain.run_turn("u1", "voice", [user_event(env, "हाँ जी, सही है।", "voice")], on_sentence=on)
    assert r2.emi == 16607 and "16,607" in " ".join(said)


async def test_a_yes_with_a_changed_number_does_not_confirm_the_old_numbers(make_env):
    env = make_env(emi_handler())
    env.store.add_event("u1", "voice", "user", "paanch lakh ka loan barah percent teen saal")
    on = lambda s: asyncio.sleep(0)
    await env.brain.run_turn("u1", "voice", [user_event(env, "EMI kitni hogi", "voice")], on_sentence=on)
    r = await env.brain.run_turn("u1", "voice", [user_event(env, "haan lekin saat lakh ka", "voice")], on_sentence=on)
    assert r.emi is None                                              # the model repeated the OLD numbers; they were not confirmed


# ---- a flat-rate assumption is a decision only the user can make ----
async def test_model_may_not_assume_a_flat_rate(make_env):
    env = make_env(emi_handler(principal=200000, rate=2, period="per_month", basis="flat", tv=2, unit="years"))
    r = await turn(env, "2 lakh ka loan, 2 rupaye sekda mahina, 2 saal. EMI kitni?")
    assert "never said the rate is flat" in env.llm.calls[1].tool_result_json["error"] and r.emi is None


async def test_a_flat_rate_the_user_did_state_is_honoured(make_env):
    env = make_env(emi_handler(principal=100000, rate=12, basis="flat", tv=1, unit="years"))
    r = await turn(env, "ek lakh, 12 percent flat, 1 saal. EMI kitni hogi?")
    assert r.emi is not None and "error" not in env.llm.calls[1].tool_result_json


# ------------------------------------------------------------------- found by the live edge-case sweep (17 Dec)
@pytest.mark.parametrize("said", ["Interest-free loan of 60000 for 12 months, what's the EMI?",
                                  "60 hazaar bina byaaj ke, 12 mahine mein, kist kitni?",
                                  "60000 ka loan, byaaj nahi lagega, 12 months"])
async def test_a_zero_rate_said_in_words_is_accepted(make_env, said):
    env = make_env(emi_handler(principal=60000, rate=0, tv=12, unit="months"))
    r = await turn(env, said)
    assert r.emi == 5000 and "₹5,000" in r.text and not r.fallback


async def test_a_zero_rate_the_user_never_said_is_still_refused(make_env):
    env = make_env(emi_handler(principal=60000, rate=0, tv=12, unit="months"))
    r = await turn(env, "60000 ka loan 12 months ke liye, EMI?")
    assert "interest rate" in env.llm.calls[1].tool_result_json["error"] and r.emi is None


async def test_a_reply_asking_for_a_photo_is_not_sent(make_env):
    replies = iter(["Haan, invoice ki photo upload kar dijiye, main dekh leti hoon.",
                    "Main photo nahi dekh sakti. Item aur amount type kar dijiye, main GST bata dungi."])
    env = make_env(lambda c: next(replies))
    r = await turn(env, "ye invoice ki photo dekh ke GST bata do")
    assert r.regenerated == 1 and "upload" not in r.text and "nahi dekh sakti" in r.text
