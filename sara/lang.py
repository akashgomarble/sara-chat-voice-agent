"""Language and script handling: detect, mirror, and don't flip on one borrowed word.

Policy (tested in tests/test_lang.py):
  * Three languages: en, hi (Devanagari), hinglish (Hindi written in Roman letters).
  * Off-the-shelf detectors are poor on romanised Hindi, so this is rules: script share first,
    then a wordlist of common Hindi words that are NOT also English words.
  * Sara's language is sticky per user. It changes only after `lang_switch_streak` consecutive
    turns in another language, or immediately on an explicit request ("reply in English").
  * Exception: a typed (not transcribed) sentence of 3+ words written mostly in Devanagari switches to Hindi at once.
  * Messages with too little signal ("ok", "👍", "5 lakh") never change anything.
  * Borrowed English words (EMI, GST, loan, shop) inside Hindi never count as English.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_DEVA = re.compile(r"[ऀ-ॿ]")
_LATIN = re.compile(r"[A-Za-z]")

# Hindi function words and common nouns that are not English words (so "do", "to", "me", "hi", "main" are out).
_ROMAN_HINDI = set("""
hai hain hoon hu ho hoga hogi honge tha thi  raha rahi rahe rahega
nahi nahin nhi na kya kyun kyu kaise kaisa kaisi kab kahan kaha kaun kitna kitni kitne
mera meri mere mujhe mujhko humara hamara  aap aapka aapki aapke aapko tum tumhara tera teri
yeh ye woh wo isko usko inka unka uska uski iska iski isme usme
kar karo karna karte karta karti kiya kiye karenge karunga karungi de dena diya lena liya
bata batao bataiye bolo boliye sunao suno dekho dekhna samajh samjha samjhi
ji haan han acha accha achha theek thik sahi bilkul bhai bhaiya didi yaar
abhi kal aaj parso subah shaam raat jaldi 
aur lekin magar par pe se ko ka ki ke mein andar toh  bhi 
bahut bohot thoda zyada jyada kam sirf bas ab phir fir jab  kuch koi sab sabko
paisa paise rupaye rupya lakh hazaar hazar crore karod
dukaan dukan shaadi shadi beti beta bete ghar kaam kaam-kaaj dhandha vyapaar maal
chahiye chahta chahti chahte milega milegi sakta sakti sakte lagta lagti
 wala wali wale liye  isliye kyunki kyuki matlab pata
dost sehat tabiyat pareshan  chinta yaad bhool bhul
""".split())

_STRONG_HINDI = {"hai", "hain", "nahi", "nahin", "kya", "mera", "meri", "aap", "kaise", "bhai", "haan", "toh"}

_EXPLICIT = [
    (re.compile(r"\b(reply|answer|speak|talk|write|respond|bolo|baat\s+kar\w*)\b[^.\n]{0,25}\b(in\s+)?english\b|\benglish\s+(mein|me|main|please|pls)\b|\bin\s+english\s+(please|pls)\b|\b(switch|back|go|come|change)\s+(back\s+)?to\s+english\b|\bspeak\s+(in\s+)?english\b|\benglish\s+(now|only)\b|\bonly\s+english\b", re.I), "en"),
    (re.compile(r"\bhinglish\s*(mein|me|main)?\b|\broman\s+(mein|me)\b", re.I), "hinglish"),
    (re.compile(r"\b(reply|answer|speak|talk|write|respond)\b[^.\n]{0,25}\bhindi\b|\bhindi\s+(mein|me|main)\s+(baat|bolo|batao|likho|jawab)|\b(switch|back|go|change)\s+(back\s+)?to\s+hindi\b", re.I), "hinglish"),
    (re.compile(r"हिंदी\s*में|हिन्दी\s*में|देवनागरी"), "hi"),
]


@dataclass(frozen=True)
class Detection:
    lang: str            # en | hi | hinglish
    script: str          # latin | deva
    neutral: bool = False  # not enough signal to count


def detect(text: str) -> Detection:
    deva = len(_DEVA.findall(text))
    latin = len(_LATIN.findall(text))
    if deva + latin < 3:
        return Detection("en", "latin", neutral=True)
    if deva / (deva + latin) >= 0.15:
        return Detection("hi", "deva")
    words = re.findall(r"[a-z']+", text.lower())
    if len(words) < 2 and not any(w in _STRONG_HINDI for w in words):
        return Detection("en", "latin", neutral=True)        # "yes", "hmm", "5 lakh": too little to judge
    hits = [w for w in words if w in _ROMAN_HINDI]
    if not hits:
        return Detection("en", "latin")
    ratio = len(hits) / max(len(words), 1)
    if len(hits) >= 2 or ratio >= 0.34 or any(h in _STRONG_HINDI for h in hits):
        # one strong Hindi word inside a long English message is borrowing, not a switch
        if len(words) >= 8 and len(hits) == 1:
            return Detection("en", "latin")
        return Detection("hinglish", "latin")
    return Detection("en", "latin")


def explicit_request(text: str) -> str | None:
    for rx, lang in _EXPLICIT:
        if rx.search(text):
            return lang
    return None


@dataclass
class LangState:
    pref: str = ""            # "" until the first real message
    cand: str = ""
    streak: int = 0
    script: str = "latin"     # script of the user's latest message with signal

    def update(self, text: str, switch_streak: int = 2, voice: bool = False) -> "LangState":
        """`voice=True`: the text is a speech-to-text transcript. A transcriber writes spoken Hinglish with Devanagari
        for the Hindi words, so its script says nothing about how the person types, and Devanagari must not flip
        a Hinglish speaker to pure Hindi. Voice can still switch English <-> Hindi/Hinglish and make explicit requests."""
        explicit = explicit_request(text)
        det = detect(text)
        if voice and det.lang == "hi":
            det = Detection("hinglish", "latin", det.neutral)
        if explicit:
            self.pref, self.cand, self.streak = explicit, "", 0
            self.script = "deva" if explicit == "hi" else "latin"
            return self
        if det.neutral:
            return self
        if not voice:
            self.script = det.script
        if not self.pref:
            self.pref = det.lang
            return self
        if not voice and det.lang == "hi" and self.pref != "hi" and script_ratio(text) >= 0.6 and len(text.split()) >= 3:
            # a typed sentence in Devanagari is not a borrowed word: nobody types a whole Devanagari line by accident
            self.pref, self.cand, self.streak = "hi", "", 0
            return self
        if det.lang == self.pref:
            self.cand, self.streak = "", 0
        elif det.lang == self.cand:
            self.streak += 1
            if self.streak >= switch_streak:
                self.pref, self.cand, self.streak = det.lang, "", 0
        else:
            self.cand, self.streak = det.lang, 1
            if switch_streak <= 1:
                self.pref, self.cand, self.streak = det.lang, "", 0
        return self

    @property
    def reply_lang(self) -> str:
        return self.pref or "en"

    @property
    def reply_script(self) -> str:
        """Chat mirrors the user's script. English is always Latin."""
        if self.reply_lang == "en":
            return "latin"
        return self.script


def script_ratio(text: str) -> float:
    """Share of letters that are Devanagari."""
    d, l = len(_DEVA.findall(text)), len(_LATIN.findall(text))
    return d / (d + l) if (d + l) else 0.0
