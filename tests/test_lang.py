import pytest

from sara.lang import LangState, detect, explicit_request, script_ratio


@pytest.mark.parametrize("text,lang", [
    ("Hello, I need a loan for my shop", "en"),
    ("what is the EMI on 5 lakh", "en"),                       # 'lakh' alone is not Hindi
    ("hi there", "en"),
    ("My dukaan is doing well this month, the festival sales were great", "en"),   # one borrowed word
    ("bhai mujhe loan chahiye 5 lakh ka", "hinglish"),
    ("kal GST file karna hai kya", "hinglish"),
    ("kitna paisa lagega", "hinglish"),
    ("मुझे लोन चाहिए", "hi"),
    ("मेरी दुकान ठीक चल रही है, GST का बिल बनाना है", "hi"),
])
def test_detect(text, lang):
    assert detect(text).lang == lang


@pytest.mark.parametrize("text", ["ok", "👍", "5 lakh", "hmm", "yes"])
def test_low_signal_is_neutral(text):
    assert detect(text).neutral


def test_sticky_does_not_flip_on_one_english_message():
    s = LangState()
    s.update("bhai kya haal hai")
    s.update("what is the EMI on 5 lakh")                      # English once
    assert s.pref == "hinglish" and s.streak == 1
    s.update("achha theek hai")                                # back to Hinglish resets the streak
    assert s.pref == "hinglish" and s.streak == 0


def test_switches_after_two_consecutive_turns():
    s = LangState()
    s.update("bhai kya haal hai")
    s.update("tell me about GST please")
    s.update("how do I register for it")
    assert s.pref == "en"


def test_explicit_request_switches_immediately():
    s = LangState()
    s.update("bhai kya haal hai")
    s.update("please reply in English")
    assert s.pref == "en"
    s.update("hindi mein baat karo")
    assert s.pref == "hinglish"


@pytest.mark.parametrize("text,lang", [
    ("reply in english please", "en"), ("english mein bolo", "en"), ("Hinglish mein baat karo", "hinglish"),
    ("हिंदी में बात करो", "hi"), ("tell me about english grammar", None),
])
def test_explicit_request(text, lang):
    assert explicit_request(text) == lang


def test_reply_script_mirrors_user():
    s = LangState()
    s.update("मुझे लोन चाहिए")
    assert (s.reply_lang, s.reply_script) == ("hi", "deva")
    e = LangState()
    e.update("I need a loan")
    assert e.reply_script == "latin"


def test_script_ratio():
    assert script_ratio("hello") == 0 and script_ratio("नमस्ते") == 1


# ---- speech-to-text writes Hinglish with Devanagari: that is the transcriber's rendering, not the user's choice ----
from sara.lang import LangState

_STT = "मुझे 5,00,000 का loan चाहिए, 12% पे 3 साल के लिए, EMI कितनी होगी?"


def test_a_devanagari_transcript_does_not_change_the_script_the_user_types_in():
    st = LangState().update("mujhe ek loan ke baare mein baat karni hai", 2)
    assert (st.pref, st.script) == ("hinglish", "latin")
    st.update(_STT, 2, voice=True)
    assert st.script == "latin"
    assert LangState().update(_STT, 2, voice=False).script == "deva"              # typed Devanagari still counts


def test_repeated_voice_transcripts_do_not_tip_hinglish_into_pure_hindi():
    st = LangState().update("mujhe ek loan ke baare mein baat karni hai", 2)
    for _ in range(4):
        st.update(_STT, 2, voice=True)
    assert st.pref == "hinglish" and st.reply_script == "latin"


def test_voice_can_still_switch_to_english_and_make_explicit_requests():
    st = LangState().update("mujhe ek loan ke baare mein baat karni hai", 2)
    for _ in range(2):
        st.update("I need a loan for my shop, what are the options for working capital", 2, voice=True)
    assert st.pref == "en"
    st.update("हिंदी में बात करो", 2, voice=True)
    assert st.pref == "hi" and st.script == "deva"


def test_a_typed_devanagari_sentence_switches_at_once():
    st = LangState().update("Hi Sara, how are you today?")
    st.update("आज बिक्री बहुत कम हुई।")
    assert st.reply_lang == "hi" and st.reply_script == "deva"


def test_one_devanagari_word_or_a_transcript_does_not_switch_at_once():
    st = LangState().update("Hi Sara, how are you today?")
    st.update("Sales were low, थोड़ा tension hai but okay")
    assert st.reply_lang != "hi"
    v = LangState().update("Hi Sara, how are you today?")
    v.update("आज बिक्री बहुत कम हुई।", voice=True)               # speech-to-text writes Hindi in Devanagari: not a typed choice
    assert v.reply_lang == "en"


@pytest.mark.parametrize("text", ["Okay, back to English. Any tip to increase footfall?", "Can we switch back to English", "English only please", "speak in English"])
def test_asking_to_go_back_to_english_is_explicit(text):
    st = LangState().update("नमस्ते, आज बिक्री बहुत कम हुई।")
    st.update(text)
    assert st.reply_lang == "en"


@pytest.mark.parametrize("text", ["What is EMI called in Hindi?", "My English is weak", "I studied in an English medium school"])
def test_mentioning_a_language_is_not_a_request(text):
    assert explicit_request(text) is None
