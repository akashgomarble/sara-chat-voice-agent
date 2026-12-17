"""Small, pure judgements about what a caller's words mean for the flow of a call. No audio, no Pipecat: unit-tested.

These exist because a real person (not a synthetic caller) on a real call showed that turn-taking is mostly about NOT
treating every sound or fragment as a turn: a "haan" over Sara, a half sentence ending in "का", her own echo."""
from __future__ import annotations

import re
from dataclasses import dataclass

_PUNCT = re.compile(r"[\s.,!?।…\-–—\"'“”‘’()\[\]]+")
_WORD = re.compile("[\\w\u0900-\u0963\u0966-\u097F]+", re.U)        # Devanagari letters/marks, but NOT the danda (U+0964) or double danda

# Said OVER someone to mean "I'm following": not a request, and not a reason to stop talking.
BACKCHANNEL = {
    "haan", "han", "ha", "haanji", "ji", "hmm", "hm", "hmmm", "mm", "mhm", "ok", "okay", "achha", "accha", "acha", "theek", "thik",
    "hai", "sahi", "yes", "yeah", "yep", "yup", "right", "sure", "oh", "ohh", "uh", "huh", "bilkul", "samjha", "samjhi",
    "हाँ", "हां", "हा", "जी", "हम्म", "हम", "ठीक", "है", "सही", "ओके", "अच्छा", "ओह", "बिल्कुल", "समझा", "समझी",
}

# A sentence ending on one of these has not finished (Hindi is verb-final, so a trailing postposition or connective is a tell).
UNFINISHED_TAIL = {
    # Hindi / Hinglish
    "ka", "ki", "ke", "ko", "mein", "me", "se", "par", "pe", "ne", "tak", "liye", "saath", "aur", "ya", "toh", "to", "lekin", "par",
    "matlab", "jaise", "kyunki", "ki", "mera", "meri", "mere", "mujhe", "tumse", "aapse", "jo", "wo", "woh", "yeh", "ye", "ek",
    "का", "की", "के", "को", "में", "से", "पर", "ने", "तक", "लिए", "साथ", "और", "या", "तो", "लेकिन", "मतलब", "जैसे", "क्योंकि", "कि",
    "मेरा", "मेरी", "मेरे", "मुझे", "तुमसे", "आपसे", "जो", "वो", "ये", "एक",
    # English
    "and", "but", "because", "so", "or", "the", "a", "an", "my", "to", "of", "in", "for", "with", "that", "which", "like", "is", "are",
}


def words(text: str) -> list[str]:
    return [w.casefold() for w in _WORD.findall(text or "")]


def is_backchannel(text: str) -> bool:
    """1-3 words, all of them acknowledgements: "haan", "haan ji", "ठीक है", "okay yeah"."""
    ws = words(text)
    return 0 < len(ws) <= 3 and all(w in BACKCHANNEL for w in ws)


def looks_unfinished(text: str) -> bool:
    """The caller probably has more to say: the text ends on a connective/postposition, a comma or an ellipsis."""
    t = (text or "").strip()
    if not t:
        return False
    if t.endswith((",", "…", "...", "—", "-")):
        return True
    ws = words(t)
    return bool(ws) and ws[-1] in UNFINISHED_TAIL and not is_backchannel(t)


def echo_share(heard: str, said: str) -> float:
    """Share of the heard words that Sara had just said (her own voice coming back through the speakers)."""
    h, s = words(heard), set(words(said))
    return sum(1 for w in h if w in s) / len(h) if h else 0.0


def looks_like_echo(heard: str, recent_said: str, *, min_words: int = 4, threshold: float = 0.8) -> bool:
    """Conservative on purpose: a person repeating one of Sara's words ("EMI") is not an echo; a whole phrase of hers is."""
    return len(words(heard)) >= min_words and echo_share(heard, recent_said) >= threshold


@dataclass
class Resume:
    """What Sara had not finished saying when she was (maybe wrongly) interrupted."""
    sentences: list            # core.Sentence, starting with the one that was cut
    at: float                  # when the interruption happened (clock seconds)

    @property
    def whole_unsaid(self) -> int:
        return max(0, len(self.sentences) - 1)
