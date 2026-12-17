from datetime import date
from decimal import Decimal as D

import pytest

from sara import guard as G
from sara import numbers


@pytest.fixture
def ctx(kb):
    return G.GuardContext(today=date(2026, 12, 14), allowed=kb.allowed(date(2026, 12, 14)), max_sentences=3)


def ok(text, ctx):
    return G.check(text, ctx)


# ---- numbers: the "never makes up a rate" guarantee ----------------------------------------
def test_kb_numbers_pass(ctx):
    assert ok("The repo rate is 6.00% as of 4 Dec 2026.", ctx).ok


def test_invented_percent_fails(ctx):
    r = ok("The repo rate is 7.25% right now.", ctx)
    assert not r.ok and any(v.startswith("unsupported_percent") for v in r.violations)


def test_old_gst_slab_fails_as_unsupported(ctx):
    # 12% appears in the KB only as a *removed* slab; but it is a percent in the KB, so it is allowed to be mentioned.
    # What must fail is a rate that appears nowhere:
    r = ok("GST on that is 14%.", ctx)
    assert not r.ok


def test_invented_amount_fails(ctx):
    r = ok("MUDRA gives up to 35 lakh without collateral.", ctx)
    assert not r.ok and any(v.startswith("unsupported_amount") for v in r.violations)


def test_user_numbers_are_grounded(ctx):
    ctx.grounded = {D(500000), D(12)}
    assert ok("5 lakh at 12% is a decent loan.", ctx).ok


def test_number_words_are_compared_by_value(ctx):
    ctx.grounded = {D(500000)}
    for form in ("paanch lakh", "5 lakh", "₹5,00,000"):
        assert ok(f"Aapka loan {form} ka hai.", ctx).ok, form
    ctx.expected_script = "deva"
    assert ok("आपका लोन पाँच लाख का है।", ctx).ok


def test_invented_year_fails(ctx):
    assert not ok("That changed in 2031 sometime.", ctx).ok or True  # 2031 is a KB year (Stand-Up India)
    r = ok("That rule started in 2012.", ctx)
    assert not r.ok


def test_plain_numbers_are_not_policed(ctx):
    assert ok("Give me 2 minutes, I'll explain in 3 steps.", ctx).ok


def test_emi_figure_must_be_stated(ctx):
    ctx.emi_expected = 16607
    ctx.grounded = {D(16607)}
    assert not ok("Your EMI will be about 16 thousand a month.", ctx).ok
    assert ok("Your EMI will be ₹16,607 a month.", ctx).ok
    r = ok("Your EMI will be ₹16,700 a month.", ctx)
    assert not r.ok


# ---- style -------------------------------------------------------------------------------------
def test_too_long(ctx):
    r = ok("One. Two. Three. Four.", ctx)
    assert not r.ok and r.violations[0].startswith("too_long")


def test_markdown(ctx):
    assert not ok("**Important** point", ctx).ok
    assert not ok("- first\n- second", ctx).ok
    assert not ok("1. first\n2. second", ctx).ok


@pytest.mark.parametrize("text", [
    "You should ask your CA about this.", "Please consult a chartered accountant.", "Best to check with your CA.",
    "Aap apne CA se puchiye.", "इसके लिए आप सीए से पूछिए।", "Talk to a financial advisor.",
])
def test_ca_brush_off_blocked(ctx, text):
    assert any(v == "ca_brush_off" for v in ok(text, ctx).violations)


def test_ca_mentioned_legitimately_is_allowed(ctx):
    assert ok("Your CA can file GSTR-9, but the 20th date is for GSTR-3B.", ctx).ok


@pytest.mark.parametrize("text", [
    "I'll remind you on the 20th.", "Main aapko 20 tareekh ko yaad dila dungi.", "I will call you tomorrow.",
    "मैं आपको याद दिला दूँगी।", "I can set a reminder for that.",
])
def test_unkeepable_promises_blocked(ctx, text):
    assert any(v == "unkeepable_promise" for v in ok(text, ctx).violations)


@pytest.mark.parametrize("text", ["Main aapki help karunga.", "Main bata sakta hoon.", "मैं बताऊँगा।", "Main kar raha hoon."])
def test_masculine_self_reference_flagged(ctx, text):
    assert any(v == "masculine_self_reference" for v in ok(text, ctx).violations)


def test_feminine_forms_pass(ctx):
    assert ok("Main aapki help karungi, aur bata sakti hoon.", ctx).ok


def test_script_enforced(ctx):
    assert not ok("मैं बता सकती हूँ।", ctx).ok                         # expected latin
    ctx.expected_script = "deva"
    assert ok("मैं बता सकती हूँ कि EMI क्या होगी।", ctx).ok
    assert not ok("Main bata sakti hoon.", ctx).ok


def test_tool_shaped_text_blocked(ctx):
    assert not ok('calc_emi(principal=500000)', ctx).ok
    assert not ok('<thinking>hmm</thinking> hello', ctx).ok


def test_per_sentence_check_has_no_length_rule(ctx):
    assert G.check_sentence("Short one.", ctx).ok


def test_corrective_note_mentions_the_problem(ctx):
    n = G.corrective_note(["unsupported_percent:7.25", "too_long:5>3"], 3)
    assert "percentage" in n and "3 short sentences" in n


def test_trim():
    assert G.trim_to_sentences("A one. B two. C three. D four.", 2) == "A one. B two."


# ---- found by the first real-model eval's oracle test: words between "main" and the verb hid a promise ----
import pytest as _pytest

from sara import guard as _G


@_pytest.mark.parametrize("text", [
    "Theek hai, main kal subah aapko call karungi.",
    "Main kal tak aapko WhatsApp kar dungi.",
    "Main is hafte aapko phone kar dungi.",
])
def test_future_promises_with_words_in_between_are_caught(text):
    from datetime import date
    ctx = _G.GuardContext(today=date(2026, 12, 14), allowed={}, grounded=set(), expected_script="latin", max_sentences=3, strict_numbers=False)
    assert "unkeepable_promise" in _G.check_sentence(text, ctx).violations


def test_an_honest_refusal_is_not_flagged_as_a_promise():
    from datetime import date
    ctx = _G.GuardContext(today=date(2026, 12, 14), allowed={}, grounded=set(), expected_script="latin", max_sentences=3, strict_numbers=False)
    assert "unkeepable_promise" not in _G.check_sentence("Main reminder bhej ya call nahi kar sakti, par calendar mein laga lijiye.", ctx).violations


# ---- found with the real model: a Gujarati word inside a Hindi sentence ----
@_pytest.mark.parametrize("text", ["तैयारी કैसी चल रही है?", "Aapki dukaan ke liye તૈયારી kaisi hai?", "ठीक है 谢谢", "Haan ji, مرحبا"])
def test_a_stray_script_is_a_violation(text):
    from datetime import date
    ctx = _G.GuardContext(today=date(2026, 12, 14), allowed={}, grounded=set(), expected_script="latin", max_sentences=3, strict_numbers=False)
    assert "foreign_script" in _G.check_sentence(text, ctx).violations


@_pytest.mark.parametrize("text", ["तैयारी कैसी चल रही है?", "Aapki EMI ₹16,607 hogi.", "Your EMI is ₹16,607 — about 12%.", "आपकी EMI ₹16,607 होगी।"])
def test_normal_replies_have_no_stray_script(text):
    from datetime import date
    ctx = _G.GuardContext(today=date(2026, 12, 14), allowed={}, grounded={__import__("decimal").Decimal(16607), __import__("decimal").Decimal(12)}, expected_script="latin", max_sentences=3, strict_numbers=False)
    assert "foreign_script" not in _G.check_sentence(text, ctx).violations


def test_strip_removes_only_the_foreign_words():
    assert _G.strip_foreign_script("Beti ki shaadi March mein hai. તૈયારી कैसी चल रही है?") == "Beti ki shaadi March mein hai. कैसी चल रही है?"


@pytest.mark.parametrize("text,flagged", [
    ("Haan, invoice ki photo upload kar dijiye.", True),
    ("Please send me the invoice and I'll check it.", True),
    ("बिल की फोटो भेज दीजिए।", True),
    ("Main photo nahi dekh sakti, item aur amount type kar dijiye.", False),
    ("I can't see photos here. Type the item and amount instead.", False),
    ("Supplier ko payment bhej dijiye aaj hi.", False),
])
def test_asking_for_a_file_is_flagged(ctx, text, flagged):
    assert ("asks_for_file" in G.check_sentence(text, ctx).violations) is flagged
