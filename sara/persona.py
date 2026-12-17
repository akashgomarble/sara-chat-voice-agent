"""Who Sara is for one profile: a woman or a man.

Every profile has its own companion gender (asha -> female, ravi -> male by default; anyone new -> female). It decides three things, and only these:
the first-person Hindi grammar the model is told to use, the grammar the guard accepts, and the text-to-speech voice. The name, tone, facts and
rules are the same for everyone. It is a property of the profile, never guessed from what the user types.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

FEMALE, MALE = "female", "male"
GENDERS = (FEMALE, MALE)
SEED_PROFILES: dict[str, str] = {}     # Sara is a woman for everyone; the UI has no switch. PUT /api/profile can still change it (API only).


def norm(gender: str | None) -> str:
    g = (gender or "").strip().lower()
    return g if g in GENDERS else FEMALE


@dataclass(frozen=True)
class Profile:
    user_id: str
    persona_gender: str = FEMALE
    tts_voice: str = ""            # "" = the default voice for that gender


def self_line(gender: str) -> str:
    """The SELF line of the per-turn note (kept out of the cached persona prefix, which is shared by everyone)."""
    if norm(gender) == MALE:
        return ("SELF: you speak as a man. First-person Hindi/Hinglish is masculine: \"main karta hoon\", \"bataunga\", \"dunga\", \"sun raha hoon\"; "
                "never \"karti hoon\", \"bataungi\", \"dungi\", \"sun rahi hoon\".")
    return ("SELF: you speak as a woman. First-person Hindi/Hinglish is feminine: \"main karti hoon\", \"bataungi\", \"dungi\", \"sun rahi hoon\"; "
            "never \"karta hoon\", \"bataunga\", \"dunga\", \"sun raha hoon\".")


# First-person feminine -> masculine for the canned lines. Only "I" forms: "awaaz nahi aa rahi" (the voice is not coming) must stay as it is.
_RULES = [
    (re.compile(r"\b(\w+?)(u|oo|)ngi\b"), lambda m: f"{m.group(1)}{m.group(2)}nga"),                        # dungi -> dunga, lagaungi -> lagaunga
    (re.compile(r"\brahi (hoon|hun|hu)\b"), r"raha \1"),
    (re.compile(r"\bkarti (hoon|hun|hu)\b"), r"karta \1"),
    (re.compile(r"\bsakti (hoon|hun|hu)\b"), r"sakta \1"),
    (re.compile(r"(ूँ|ूं|ँ|ं)गी"), r"\1गा"),                                                              # दूँगी -> दूँगा, लगाऊँगी -> लगाऊँगा
    (re.compile(r"रही (हूँ|हूं)"), r"रहा \1"),
    (re.compile(r"करती (हूँ|हूं)"), r"करता \1"),
]


# masculine -> feminine, for repairing a reply after the profile switched back to a woman
_RULES_F = [
    (re.compile(r"\b(main|mai|mein)\b([^.!?\n]{0,30}?)\b(\w+?)(u|oo|)nga\b", re.I), lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}{m.group(4)}ngi"),
    (re.compile(r"\braha (hoon|hun|hu)\b"), r"rahi \1"),
    (re.compile(r"\bkarta (hoon|hun|hu)\b"), r"karti \1"),
    (re.compile(r"\bsakta (hoon|hun|hu)\b"), r"sakti \1"),
    (re.compile(r"\b(jaanta|janta) (hoon|hun|hu)\b"), r"jaanti \2"),
    (re.compile(r"\bsamajhta (hoon|hun|hu)\b"), r"samajhti \1"),
    (re.compile(r"(मैं[^.!?।\n]{0,30}?)(ूँ|ूं|ँ|ं)गा"), r"\1\2गी"),
    (re.compile(r"रहा (हूँ|हूं)"), r"रही \1"),
    (re.compile(r"(करता|सकता|जानता|समझता) (हूँ|हूं)"), lambda m: m.group(1)[:-1] + "ी " + m.group(2)),
]
_RULES_M_EXTRA = [
    (re.compile(r"\b(jaanti|janti) (hoon|hun|hu)\b"), r"jaanta \2"),
    (re.compile(r"\bsamajhti (hoon|hun|hu)\b"), r"samajhta \1"),
    (re.compile(r"(करती|सकती|जानती|समझती) (हूँ|हूं)"), lambda m: m.group(1)[:-1] + "ा " + m.group(2)),
]


def masculinize(text: str) -> str:
    for rx, rep in _RULES + _RULES_M_EXTRA:
        text = rx.sub(rep, text)
    return text


def feminize(text: str) -> str:
    for rx, rep in _RULES_F:
        text = rx.sub(rep, text)
    return text


def for_gender(text: str, gender: str) -> str:
    return masculinize(text) if norm(gender) == MALE else text


def repair(text: str, gender: str) -> str:
    """Put the model's first-person grammar right for this profile (used when the guard flags the other gender)."""
    return masculinize(text) if norm(gender) == MALE else feminize(text)
