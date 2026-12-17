"""Judgements about call flow, found necessary by a real call."""
import pytest

from sara.voice.core import Sentence, unspoken
from sara.voice.turns import Resume, echo_share, is_backchannel, looks_like_echo, looks_unfinished


@pytest.mark.parametrize("text", ["haan", "Haan ji.", "हाँ", "हां जी", "ठीक है", "okay", "yeah yeah", "hmm", "जी", "achha", "bilkul"])
def test_acknowledgements_are_backchannel(text):
    assert is_backchannel(text)


@pytest.mark.parametrize("text", ["haan mujhe loan chahiye", "5 lakh", "ruko", "nahi", "EMI kitni hogi", "kya", "हाँ लेकिन 7 लाख", "", "haan haan haan haan"])
def test_requests_and_corrections_are_not_backchannel(text):
    assert not is_backchannel(text)


@pytest.mark.parametrize("text", [
    "EMI का।", "मुझे तुमसे पूछना है कि", "mujhe tumse poochna hai ki", "mera ek business hai aur", "I need a loan for my", "तो मुझे थोड़ी सी finance के around मदद चाहिए,",
    "and then...", "मेरा", "yaar mujhe",
])
def test_these_obviously_have_more_to_come(text):
    assert looks_unfinished(text)


@pytest.mark.parametrize("text", [
    "EMI कितनी होगी?", "मुझे 5 लाख का loan चाहिए।", "haan sahi hai", "mujhe loan chahiye", "What is the GST rate?", "ठीक है", "नमस्ते Sara", "Okay.", "5 lakh 12 percent 3 saal",
])
def test_complete_requests_are_answered_at_once(text):
    assert not looks_unfinished(text)


def test_her_own_phrase_coming_back_is_an_echo_but_one_shared_word_is_not():
    said = "आपकी EMI ₹16,607 होगी। तीन साल में कुल ₹5,97,859 चुकाएंगे"
    assert looks_like_echo("तीन साल में कुल चुकाएंगे", said)
    assert not looks_like_echo("EMI", said)                                   # too short to judge
    assert not looks_like_echo("mujhe 7 lakh ka loan chahiye EMI", said)      # mostly new words
    assert echo_share("", said) == 0.0


def test_unspoken_returns_from_the_cut_sentence_onwards():
    snts = [Sentence("Ek do.", "ek do"), Sentence("Teen char paanch.", "teen char paanch"), Sentence("Chhe.", "chhe")]
    assert [s.display for s in unspoken(snts, "ek do teen")] == ["Teen char paanch.", "Chhe."]    # cut inside the 2nd
    assert [s.display for s in unspoken(snts, "ek do")] == ["Teen char paanch.", "Chhe."]
    assert unspoken(snts, "ek do teen char paanch chhe") == []
    assert [s.display for s in unspoken(snts, "")] == ["Ek do.", "Teen char paanch.", "Chhe."]
    assert Resume(unspoken(snts, "ek do teen"), 0.0).whole_unsaid == 1
