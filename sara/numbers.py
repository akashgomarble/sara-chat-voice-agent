"""Indian number handling: parse what people say, speak what we compute.

Parsing (text -> numbers) is used for three guarantees:
  * EMI grounding  : the tool's inputs must be numbers the user actually said
  * reply guard    : every ₹ / % / year in Sara's reply must come from a verified source
  * memory         : money figures are stored as numbers, not strings

It understands digits ("5,00,000", "50k", "1.5 cr"), Devanagari digits, Roman Hindi
number words ("paanch lakh", "dedh lakh", "sadhe teen lakh", "pachees hazaar") and
Devanagari number words ("पाँच लाख", "डेढ़ लाख").

Speaking (numbers -> words) is used only on the voice path, so TTS never has to
guess how to read "₹1,07,000".
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal as D

# --------------------------------------------------------------------------
# Vocabulary
# --------------------------------------------------------------------------

_ROMAN_1_100 = (
    "ek do teen char paanch chhe saat aath nau das "
    "gyarah barah terah chaudah pandrah solah satrah atharah unnis bees "
    "ikkis baais teis chaubis pachchis chhabbis sattais atthais untis tees "
    "ikatis battis taintis chauntis paintis chhattis saintis adtis untalis chalis "
    "iktalis bayalis taitalis chavalis paintalis chhiyalis saintalis adtalis unchas pachas "
    "ikyavan baavan tirpan chauvan pachpan chhappan sattavan atthavan unsath saath "
    "iksath baasath tirsath chausath painsath chhiyasath sadsath adsath unhattar sattar "
    "ikhattar bahattar tihattar chauhattar pachhattar chhihattar satattar athattar unnaasi assi "
    "ikyaasi bayaasi tiraasi chauraasi pachaasi chhiyaasi sattaasi atthaasi navaasi nabbe "
    "ikyaanave baanave tiraanave chauraanave pachaanave chhiyaanave sattaanave atthaanave ninyaanave sau"
).split()

_DEVA_1_100 = (
    "एक दो तीन चार पाँच छह सात आठ नौ दस "
    "ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह उन्नीस बीस "
    "इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस तीस "
    "इकतीस बत्तीस तैंतीस चौंतीस पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस चालीस "
    "इकतालीस बयालीस तैंतालीस चौवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास पचास "
    "इक्यावन बावन तिरपन चौवन पचपन छप्पन सत्तावन अट्ठावन उनसठ साठ "
    "इकसठ बासठ तिरसठ चौंसठ पैंसठ छियासठ सड़सठ अड़सठ उनहत्तर सत्तर "
    "इकहत्तर बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उनासी अस्सी "
    "इक्यासी बयासी तिरासी चौरासी पचासी छियासी सत्तासी अट्ठासी नवासी नब्बे "
    "इक्यानवे बानवे तिरानवे चौरानवे पंचानवे छियानवे सत्तानवे अट्ठानवे निन्यानवे सौ"
).split()
assert len(_ROMAN_1_100) == 100 and len(_DEVA_1_100) == 100

WORDS: dict[str, D] = {}
for _i, (_r, _d) in enumerate(zip(_ROMAN_1_100, _DEVA_1_100), start=1):
    WORDS[_r] = D(_i)
    WORDS[_d] = D(_i)

# common spelling variants (Roman transliteration is wildly inconsistent)
_VARIANTS = {
    "chaar": 4, "panch": 5, "paanch": 5, "chhah": 6, "che": 6, "chhe": 6, "chah": 6,
    "nau": 9, "no": None, "gyaarah": 11, "baarah": 12, "baraha": 12, "pachees": 25, "pachis": 25,
    "pacchis": 25, "pachchees": 25, "bis": 20, "tis": 30, "chalees": 40, "pachaas": 50,
    "saath": 60, "sath": 60, "satar": 70, "assi": 80, "nabbe": 90, "sou": 100, "sau": 100,
    "pachpan": 55, "pandra": 15, "pandrah": 15, "solaa": 16, "athaara": 18,
    "पांच": 5, "पन्द्रह": 15, "छः": 6, "चौबिस": 24, "पच्चिस": 25,
}
for _k, _v in _VARIANTS.items():
    if _v:
        WORDS[_k] = D(_v)
# "no" is an English word; do not treat it as 9.
WORDS.pop("no", None)
# EN number words 1-20 + tens (people say "twenty five thousand" in Hindi sentences)
for _i, _w in enumerate("one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
                        "fifteen sixteen seventeen eighteen nineteen twenty".split(), start=1):
    WORDS[_w] = D(_i)
for _w, _v in zip("thirty forty fifty sixty seventy eighty ninety".split(), range(30, 100, 10)):
    WORDS[_w] = D(_v)
WORDS["hundred"] = D(100)
# "sau" means 100 as a multiplier, not a bare word; it is handled via MULT. Keep bare 100 too ("sau rupaye").

_EN_TENS_WORDS = {"twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"}
_EN_ONES_WORDS = {"one", "two", "three", "four", "five", "six", "seven", "eight", "nine"}

MULT: dict[str, D] = {
    # words
    "hazaar": D(1000), "hazar": D(1000), "hajar": D(1000), "hajaar": D(1000), "thousand": D(1000),
    "हज़ार": D(1000), "हजार": D(1000),
    "lakh": D(100000), "lakhs": D(100000), "lac": D(100000), "lacs": D(100000), "लाख": D(100000),
    "crore": D(10000000), "crores": D(10000000), "karod": D(10000000), "करोड़": D(10000000), "करोड": D(10000000),
    "million": D(1000000),
    # suffixes
    "k": D(1000), "l": D(100000), "cr": D(10000000), "m": D(1000000),
}
SAU = {"sau", "सौ", "hundred"}

# half/quarter forms: value is the whole number they stand for (as a base before a multiplier)
FRACTION = {
    "dedh": D("1.5"), "डेढ़": D("1.5"), "डेढ": D("1.5"), "derh": D("1.5"),
    "dhai": D("2.5"), "adhai": D("2.5"), "ढाई": D("2.5"), "dhaai": D("2.5"),
    "sava": D("1.25"), "सवा": D("1.25"), "sawa": D("1.25"),
    "aadha": D("0.5"), "adha": D("0.5"), "आधा": D("0.5"),
}
SADHE = {"sadhe", "साढ़े", "साढे", "saade"}   # sadhe + N = N + 0.5
PAUNE = {"paune", "पौने"}                      # paune + N = N - 0.25

PERCENT = {"%", "percent", "pct", "prati", "pratishat", "pratisat", "fisad", "fisdi", "प्रतिशत",
           "फीसदी", "फ़ीसदी", "फीसद", "sekda", "saikda", "sainkda", "सैकड़ा", "takka", "टका"}
RUPEE = {"₹", "rs", "inr", "rupaye", "rupaya", "rupees", "rupee", "rupay", "रुपये", "रुपया", "रुपए", "रू"}
MONTHS = {"jan", "january", "feb", "february", "mar", "march", "apr", "april", "may", "jun", "june", "jul", "july",
          "aug", "august", "sep", "sept", "september", "oct", "october", "nov", "november", "dec", "december"}

_DEVA_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


@dataclass(frozen=True)
class Mention:
    value: D
    kind: str          # amount | percent | year | date | plain
    raw: str


# --------------------------------------------------------------------------
# Tokenising
# --------------------------------------------------------------------------

def _tokens(text: str) -> list[str]:
    t = text.translate(_DEVA_DIGITS).lower()
    t = re.sub(r"(?<=\d),(?=\d)", "", t)                      # 5,00,000 -> 500000
    t = t.replace("₹", " ₹ ").replace("%", " % ")
    t = re.sub(r"\brs\.?(?=\s|\d)", " rs ", t)
    t = re.sub(r"(?<=\d)(?=[a-zऀ-ॿ])", " ", t)       # 5L, 50k, 5लाख -> split digit from unit
    t = re.sub(r"(?<=[a-zऀ-ॿ])(?=\d)", " ", t)       # rs5000 -> rs 5000
    t = re.sub(r"(?<=\d)\.(?=\s|$)", " ", t)                   # sentence-final period after a number
    t = re.sub(r"(?<=[a-zऀ-ॿ])\.(?=\s|$)", " ", t)          # ...and after a word: "₹10 lakh." was read as ₹10 (found live)
    t = re.sub(r"[()\[\]{}\"'“”‘’!?;:/\\|,।\-–—]", " ", t)
    return [x for x in t.split() if x]


def _is_num(tok: str) -> bool:
    return bool(re.fullmatch(r"\d+(?:\.\d+)?", tok))


def _base(tokens: list[str], i: int) -> tuple[D, int] | None:
    """Parse a base value at i -> (value, next_i). Digits, words, sadhe/paune/fractions."""
    if i >= len(tokens):
        return None
    tok = tokens[i]
    if _is_num(tok):
        return D(tok), i + 1
    if tok in SADHE and i + 1 < len(tokens):
        nxt = _base(tokens, i + 1)
        if nxt and nxt[0] == nxt[0].to_integral_value():
            return nxt[0] + D("0.5"), nxt[1]
        return None
    if tok in PAUNE and i + 1 < len(tokens):
        nxt = _base(tokens, i + 1)
        if nxt:
            return nxt[0] - D("0.25"), nxt[1]
        return None
    if tok in FRACTION:
        return FRACTION[tok], i + 1
    if tok in _EN_TENS_WORDS and i + 1 < len(tokens) and tokens[i + 1] in _EN_ONES_WORDS:
        return WORDS[tok] + WORDS[tokens[i + 1]], i + 2        # "twenty five"
    if tok in WORDS:
        return WORDS[tok], i + 1
    return None


def _segment(tokens: list[str], i: int) -> tuple[D, D, int, bool] | None:
    """One 'N unit' segment -> (value, magnitude, next_i, has_multiplier)."""
    b = _base(tokens, i)
    if not b:
        return None
    val, j = b
    # "do sau" / "paanch sau" -> hundreds
    if j < len(tokens) and tokens[j] in SAU and not (val == 100 and tokens[i] in SAU):
        val, j = val * 100, j + 1
        mag = D(100)
        # "do sau pachas" handled by caller chain as smaller bare tail (rare); stop here
        # but allow "paanch sau hazaar"? (not idiomatic) -> no
        if j < len(tokens) and tokens[j] in MULT and MULT[tokens[j]] >= 1000 and tokens[j] not in ("k", "l", "m", "cr"):
            return val * MULT[tokens[j]] / 100, MULT[tokens[j]], j + 1, True
        return val, mag, j, True
    if j < len(tokens) and tokens[j] in MULT:
        # single-letter suffixes only count directly after a digit token ("5L", "50k")
        m = tokens[j]
        if len(m) <= 2 and m in ("k", "l", "m", "cr") and not _is_num(tokens[i]):
            return val, D(1), j, False
        return val * MULT[m], MULT[m], j + 1, True
    return val, D(1), j, False


# --------------------------------------------------------------------------
# Public parsing API
# --------------------------------------------------------------------------

_RANGE = {"se", "to", "ya", "or", "till", "until", "से", "या"}


def scan(text: str) -> list[Mention]:
    """Find every number in `text`, classified as amount / percent / year / date / plain."""
    toks = _tokens(text)
    out: list[Mention] = []
    i = 0
    while i < len(toks):
        seg = _segment(toks, i)
        if not seg:
            i += 1
            continue
        total, mag, j, has_mult = seg
        start = i
        # chain: "5 lakh 20 hazaar", "ek lakh pachas hazaar" (descending magnitudes, each multiplied)
        while has_mult and mag > 1:
            nxt = _segment(toks, j)
            if nxt and nxt[3] and nxt[1] < mag:
                total += nxt[0]
                mag, j = nxt[1], nxt[2]
            else:
                break
        # "solah hazaar chhe sau saat" = 16607, "छह सौ पचास" = 650: a hundreds group may carry a bare
        # word tail below 100. Only after "sau" (never after lakh/hazaar), so "paanch lakh teen saal"
        # stays 5 lakh and 3 years.
        # After lakh/hazaar the tail is taken only when a rupee word follows ("das lakh teen rupaye").
        if has_mult and j < len(toks) and toks[j] in WORDS and not _is_num(toks[j]):
            tail = _base(toks, j)
            if (tail and tail[0] == tail[0].to_integral_value() and 0 < tail[0] < 100
                    and (mag == 100 or (tail[1] < len(toks) and toks[tail[1]] in RUPEE))):
                total += tail[0]
                j = tail[1]
        # a range shares its unit: "₹10-20 lakh", "₹10 se ₹20 lakh", "10 to 20 lakh" = 10 lakh to 20 lakh.
        # Only when the second number is bigger, so "₹500 se 2 lakh" stays ₹500.
        if not has_mult:
            k = j + 1 if j < len(toks) and toks[j] in _RANGE else j
            k = k + 1 if k < len(toks) and toks[k] in RUPEE else k
            nseg = _segment(toks, k) if k < len(toks) else None
            if nseg and nseg[3] and nseg[1] > 1 and total < nseg[0] / nseg[1]:
                total, has_mult = total * nseg[1], True
        raw = " ".join(toks[start:j])
        prev = toks[start - 1] if start > 0 else ""
        nxt_tok = toks[j] if j < len(toks) else ""
        nxt2 = toks[j + 1] if j + 1 < len(toks) else ""
        kind = "plain"
        sekda = nxt_tok in RUPEE and nxt2 in PERCENT      # "2 rupaye sekda" = 2 percent, not Rs 2
        if sekda or nxt_tok in PERCENT or (nxt_tok == "per" and nxt2 in ("cent",)) or prev in ("@",):
            kind = "percent"
        elif prev in RUPEE or nxt_tok in RUPEE or has_mult:
            kind = "amount"
        elif total == total.to_integral_value() and 1900 <= total <= 2100 and len(toks[start]) == 4:
            kind = "year"
        elif nxt_tok in MONTHS or prev in MONTHS:
            kind = "date"
        # a bare 'sau'/'hundred' word alone is not interesting
        if not (len(toks[start:j]) == 1 and toks[start] in SAU and kind == "plain"):
            out.append(Mention(total, kind, raw))
        i = max(j, start + 1)
        if kind == "percent":
            i = j + (2 if sekda else 1)
    return out


def number_set(text: str) -> set[D]:
    """All numeric values mentioned (normalised). Used for grounding checks."""
    vals: set[D] = set()
    for m in scan(text):
        vals.add(m.value.normalize())
    return vals


def parse_amount(text: str) -> D | None:
    """First amount-like number in text (₹ or multiplier-qualified), else first number."""
    ms = scan(text)
    for m in ms:
        if m.kind == "amount":
            return m.value
    return ms[0].value if ms else None


def approx_in(value, values: set[D], tol: D = D("0.005")) -> bool:
    v = D(str(value))
    return any(abs(v - x) <= tol for x in values)


# --------------------------------------------------------------------------
# Speaking numbers (voice path)
# --------------------------------------------------------------------------

_EN_ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_EN_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def _en_below_100(n: int) -> str:
    if n < 20:
        return _EN_ONES[n]
    t, o = divmod(n, 10)
    return _EN_TENS[t] + (f" {_EN_ONES[o]}" if o else "")


def to_english_words(n: int) -> str:
    """Indian-style English: 107000 -> 'one lakh seven thousand'."""
    if n == 0:
        return "zero"
    parts = []
    for unit, name in ((10_000_000, "crore"), (100_000, "lakh"), (1000, "thousand"), (100, "hundred")):
        q, n = divmod(n, unit)
        if q:
            parts.append(f"{to_english_words(q)} {name}")
    if n:
        parts.append(_en_below_100(n))
    return " ".join(parts)


def to_hindi_words(n: int, script: str = "latin") -> str:
    """16607 -> 'solah hazaar chhe sau saat' (latin) / 'सोलह हज़ार छह सौ सात' (deva)."""
    table = _DEVA_1_100 if script == "deva" else _ROMAN_1_100
    names = ({10_000_000: "करोड़", 100_000: "लाख", 1000: "हज़ार", 100: "सौ"} if script == "deva"
             else {10_000_000: "crore", 100_000: "lakh", 1000: "hazaar", 100: "sau"})
    zero = "शून्य" if script == "deva" else "zero"
    if n == 0:
        return zero
    if n == 100:
        return table[99]
    parts = []
    for unit in (10_000_000, 100_000, 1000, 100):
        q, n = divmod(n, unit)
        if q:
            parts.append(f"{to_hindi_words(q, script)} {names[unit]}")
    if n:
        parts.append(table[n - 1])
    return " ".join(parts)


def _decimal_words(s: str, speak) -> str:
    """'12.5' -> 'twelve point five'."""
    whole, _, frac = s.partition(".")
    out = speak(int(whole))
    if frac:
        out += " point " + " ".join(_EN_ONES[int(c)] for c in frac)
    return out


def verbalise(text: str, lang: str = "en", script: str = "latin") -> str:
    """Rewrite digits, ₹, % and acronyms into words so TTS never has to guess.

    lang: en | hi | hinglish.  script: latin | deva (only affects Hindi number words).
    """
    hindi = lang in ("hi", "hinglish")
    speak = (lambda n: to_hindi_words(n, script)) if hindi else to_english_words
    rupee_w = ("रुपये" if script == "deva" else "rupaye") if hindi else "rupees"
    pct_w = ("प्रतिशत" if script == "deva" else "percent") if hindi else "percent"
    point = "दशमलव" if script == "deva" and hindi else "point"

    def num_words(raw: str) -> str:
        raw = raw.replace(",", "")
        if "." in raw:
            whole, frac = raw.split(".", 1)
            digs = " ".join((_DEVA_1_100[int(c) - 1] if script == "deva" and hindi and c != "0"
                             else ("शून्य" if script == "deva" and hindi else _EN_ONES[int(c)])) for c in frac) if not (hindi and script != "deva") \
                else " ".join(_EN_ONES[int(c)] if c == "0" else _ROMAN_1_100[int(c) - 1] for c in frac)
            return f"{speak(int(whole))} {point} {digs}"
        return speak(int(raw))

    # ₹16,607  /  Rs. 16,607  /  16,607 rupees
    text = re.sub(r"(?:₹|Rs\.?|INR)\s*(\d[\d,]*(?:\.\d+)?)", lambda m: f"{num_words(m.group(1))} {rupee_w}", text, flags=re.I)
    text = re.sub(r"(\d[\d,]*(?:\.\d+)?)\s*%", lambda m: f"{num_words(m.group(1))} {pct_w}", text)
    text = re.sub(r"\d[\d,]*(?:\.\d+)?", lambda m: num_words(m.group(0)), text)
    # acronyms spelled out
    spelled = {"EMI": ("ई एम आई", "E M I"), "GST": ("जी एस टी", "G S T"), "CIBIL": ("सिबिल", "sibil"),
               "MUDRA": ("मुद्रा", "mudra"), "UPI": ("यू पी आई", "U P I"), "GSTR": ("जी एस टी आर", "G S T R"),
               "RBI": ("आर बी आई", "R B I"), "MSME": ("एम एस एम ई", "M S M E"), "NBFC": ("एन बी एफ सी", "N B F C")}
    for k, (d, l) in spelled.items():
        text = re.sub(rf"\b{k}\b", d if (script == "deva" and hindi) else l, text)
    return re.sub(r"\s+", " ", text).strip()
