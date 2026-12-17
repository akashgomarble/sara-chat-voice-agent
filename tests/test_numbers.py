from decimal import Decimal as D

import pytest

from sara import numbers as N


def vals(text, kind=None):
    return [m.value for m in N.scan(text) if kind is None or m.kind == kind]


@pytest.mark.parametrize("text,expected", [
    ("5 lakh", 500000), ("₹5,00,000", 500000), ("5L", 500000), ("50k", 50000), ("1.5 cr", 15000000),
    ("dedh lakh", 150000), ("dhai lakh", 250000), ("sadhe teen lakh", 350000), ("sava lakh", 125000),
    ("pachees hazaar", 25000), ("pachas hazaar", 50000), ("ek lakh pachas hazaar", 150000),
    ("पाँच लाख", 500000), ("डेढ़ लाख", 150000), ("५ लाख", 500000), ("साढ़े तीन लाख", 350000),
    ("do sau rupaye", 200), ("Rs. 5000.", 5000), ("rs5000", 5000), ("twenty five thousand", 25000),
])
def test_amounts(text, expected):
    assert vals(text, "amount") and vals(text, "amount")[0] == D(expected)


def test_pachees_and_pachaas_are_different_numbers():
    # The classic speech-to-text confusion the EMI read-back protects against.
    assert vals("pachees hazaar")[0] == 25000 and vals("pachas hazaar")[0] == 50000


@pytest.mark.parametrize("text,expected", [("12%", 12), ("barah percent", 12), ("12 percent", 12), ("12.5%", D("12.5")),
                                           ("2 rupaye sekda", 2), ("do takka", 2), ("3 rupaye sekda mahina", 3),
                                           ("5 per cent", 5)])
def test_percent(text, expected):
    assert vals(text, "percent")[0] == D(expected)


def test_per_alone_is_not_percent():
    ms = N.scan("10 crore per borrower")
    assert [m.kind for m in ms] == ["amount"]


def test_years_and_dates():
    ms = {m.kind: m.value for m in N.scan("on 4 Dec 2026")}
    assert ms["date"] == 4 and ms["year"] == 2026


def test_plain_numbers_stay_plain():
    assert [m.kind for m in N.scan("I have 2 shops and 3 staff")] == ["plain", "plain"]
    assert [m.kind for m in N.scan("3 saal")] == ["plain"]


def test_gstr_label_is_not_an_amount():
    assert all(m.kind != "amount" for m in N.scan("GSTR-3B 20 tareekh"))


def test_number_set_normalises():
    assert N.number_set("5 lakh aur ₹5,00,000") == {D(500000).normalize()}


def test_words_roundtrip_exhaustive_1_to_100():
    for n in range(1, 101):
        for script in ("latin", "deva"):
            w = N.to_hindi_words(n, script)
            assert N.WORDS[w] == n


@pytest.mark.parametrize("n,expected", [(16607, "solah hazaar chhe sau saat"), (100000, "ek lakh"), (250000, "dhai lakh") if False else (250000, "do lakh pachas hazaar")])
def test_to_hindi_words(n, expected):
    assert N.to_hindi_words(n) == expected


def test_to_english_words_indian_style():
    assert N.to_english_words(107000) == "one lakh seven thousand"
    assert N.to_english_words(16607) == "sixteen thousand six hundred seven"


def test_verbalise_leaves_no_digits_or_symbols():
    for lang, script in (("en", "latin"), ("hinglish", "latin"), ("hi", "deva")):
        out = N.verbalise("Aapki EMI ₹16,607 hogi, 12% pe, 36 mahine, GST 18%, ₹1,07,000 aur 12.5%.", lang, script)
        assert not any(c.isdigit() for c in out) and "₹" not in out and "%" not in out, out


def test_verbalise_roman_hindi_example():
    out = N.verbalise("EMI ₹16,607 hogi", "hinglish")
    assert "solah hazaar chhe sau saat rupaye" in out


# ---- speech-to-text hands us number WORDS: compound hundreds must not split (found with a live Sarvam call) ----
import random

import pytest

from sara import numbers as _N


@pytest.mark.parametrize("text,expected", [
    ("आपकी EMI लगभग सोलह हज़ार छह सौ सात रुपये होगी", 16607),     # the exact transcript Sarvam returned
    ("solah hazaar chhe sau saat rupaye", 16607),
    ("छह सौ पचास", 650),
    ("ek hazaar do sau paanch", 1205),
    ("do sau", 200),
    ("तीन सौ पाँच रुपये", 305),
    ("das lakh untalis hazaar teen rupaye", 1039003),
])
def test_compound_number_words_parse_as_one_amount(text, expected):
    got = [m.value for m in _N.scan(text) if m.kind == "amount"]
    assert got == [expected]


@pytest.mark.parametrize("text", ["paanch lakh teen saal", "पाँच लाख तीन साल के लिए", "5 lakh 3 saal"])
def test_tenure_after_a_lakh_stays_separate(text):
    ms = _N.scan(text)
    assert [(m.kind, int(m.value)) for m in ms] == [("amount", 500000), ("plain", 3)]


def test_everything_sara_speaks_parses_back_to_the_same_number():
    random.seed(7)
    sample = [7, 19, 100, 101, 999, 1000, 16607, 99999, 100000, 500000, 1234567] + random.sample(range(1, 2_000_000), 300)
    for n in sample:
        for lang, script in (("hinglish", "latin"), ("hi", "deva")):
            spoken = _N.verbalise(f"₹{n:,}", lang, script)
            got = [m.value for m in _N.scan(spoken) if m.kind in ("amount", "plain")]
            assert [int(g) for g in got] == [n], (n, spoken)


@pytest.mark.parametrize("text,values", [
    ("limit ₹10-20 lakh", [1000000, 2000000]),
    ("₹10 se ₹20 lakh", [1000000, 2000000]),
    ("10 to 20 lakh", [1000000, 2000000]),
    ("₹500 se 2 lakh", [500, 200000]),           # the second number is smaller: no shared unit
])
def test_a_range_shares_its_unit(text, values):
    # found live: "₹10-20 lakh" was read as ₹10, the guard called it invented and the reply fell back
    from sara.numbers import scan
    assert [int(m.value) for m in scan(text) if m.kind == "amount"] == values


@pytest.mark.parametrize("text,value", [("Tripura mein ₹10 lakh. Lekin", 1000000), ("loan 5 lakh.", 500000), ("₹2 crore.", 20000000), ("50 hazaar.", 50000)])
def test_an_amount_at_the_end_of_a_sentence_keeps_its_unit(text, value):
    # found live: the full stop stuck to "lakh." so the unit was missed; the guard called ₹10 invented and the reply fell back
    from sara.numbers import scan
    assert [int(m.value) for m in scan(text) if m.kind == "amount"] == [value]
