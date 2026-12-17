"""Fixed lines Sara says when generation can't be trusted or isn't needed. No LLM involved.

Three languages x two scripts. Keyed by (lang, script). Every line is first-person feminine
Hindi where relevant (converted for a male profile), and none of them is a "ask your CA" brush-off.
"""
from __future__ import annotations

from . import persona


def _key(lang: str, script: str) -> str:
    if lang == "en":
        return "en"
    return "hi" if script == "deva" else "hinglish"


_T = {
    # honest "I don't have a verified number", still useful
    "unverified": {
        "en": "I don't have a verified figure for that, and I won't guess a number. Tell me a bit more about your case and I'll walk you through how to check it properly.",
        "hinglish": "Iska pakka verified number mere paas nahi hai, aur main andaza nahi lagaungi. Aap thoda aur batao, main step by step bata dungi ki sahi jagah se kaise check karna hai.",
        "hi": "इसका पक्का सत्यापित आँकड़ा मेरे पास नहीं है, और मैं अंदाज़ा नहीं लगाऊँगी। आप थोड़ा और बताइए, मैं सही जगह से जाँचने का तरीका बता दूँगी।",
    },
    "error": {
        "en": "Sorry, I lost the thread for a second. Can you say that again?",
        "hinglish": "Sorry, ek second ke liye network atak gaya. Aap phir se bolenge?",
        "hi": "माफ़ कीजिए, एक पल के लिए नेटवर्क अटक गया। आप फिर से बोलेंगे?",
    },
    "trailed": {      # the model stream died after Sara had already started speaking
        "en": "Sorry, my line broke up there. Where were we?",
        "hinglish": "Sorry, line thodi kat gayi. Aap bol rahe the?",
        "hi": "माफ़ कीजिए, लाइन कट गई थी। आप कुछ कह रहे थे?",
    },
    "refusal": {
        "en": "I can't help with that one, but I'm here for your business and money questions.",
        "hinglish": "Isme main madad nahi kar paungi, par aapke business aur paise ke sawaalon ke liye main hoon.",
        "hi": "इसमें मैं मदद नहीं कर पाऊँगी, पर आपके बिज़नेस और पैसे के सवालों के लिए मैं हूँ।",
    },
    "forgot": {
        "en": "Done, I've forgotten that.",
        "hinglish": "Ho gaya, maine woh bhula diya.",
        "hi": "हो गया, मैंने वह भुला दिया।",
    },
    # voice
    "greeting": {
        "en": "Hello, I'm listening.",
        "hinglish": "Haan ji, boliye.",
        "hi": "हाँ जी, बोलिए।",
    },
    "greeting_back": {
        "en": "Hello again, go ahead.",
        "hinglish": "Haan ji, boliye, main sun rahi hoon.",
        "hi": "हाँ जी, बोलिए, मैं सुन रही हूँ।",
    },
    "checkin": {
        "en": "Hello? I'm still here.",
        "hinglish": "Hello? Main yahin hoon.",
        "hi": "हैलो? मैं यहीं हूँ।",
    },
    "idle_bye": {
        "en": "I can't hear you, so I'll end the call. Text me here anytime.",
        "hinglish": "Awaaz nahi aa rahi, main call band kar rahi hoon. Aap yahin chat pe likh dijiye.",
        "hi": "आवाज़ नहीं आ रही, मैं कॉल बंद कर रही हूँ। आप यहीं चैट पर लिख दीजिए।",
    },
    "filler": {
        "en": "Hmm, one second.",
        "hinglish": "Hmm, ek second.",
        "hi": "हम्म, एक सेकंड।",
    },
    "filler_calc": {
        "en": "One second, let me work that out.",
        "hinglish": "Ek second, hisaab lagati hoon.",
        "hi": "एक सेकंड, हिसाब लगाती हूँ।",
    },
    "reconnect": {
        "en": "Sorry, the call dropped. You were saying?",
        "hinglish": "Haan, call kat gaya tha. Aap bol rahe the?",
        "hi": "हाँ, कॉल कट गया था। आप बोल रहे थे?",
    },
    # the model is unreachable AGAIN: say so differently each time instead of repeating one apology, and stop after the third
    "error_again": {
        "en": "I still can't reach my brain properly. Give me a moment, or type it in the chat and I'll answer there.",
        "hinglish": "Abhi bhi connection theek nahi ho raha. Thoda ruk ke bolna, ya chat mein likh dijiye.",
        "hi": "अभी भी कनेक्शन ठीक नहीं हो रहा। थोड़ा रुककर बोलिए, या चैट में लिख दीजिए।",
    },
    "error_giveup": {
        "en": "I can't get a connection right now, so I'll end the call. What you said is saved, and you can write to me in the chat.",
        "hinglish": "Abhi connection nahi mil raha, isliye main call band kar rahi hoon. Aapki baatein save hain, aap chat mein likh dijiye.",
        "hi": "अभी कनेक्शन नहीं मिल रहा, इसलिए मैं कॉल बंद कर रही हूँ। आपकी बातें सेव हैं, आप चैट में लिख दीजिए।",
    },
    "didnt_catch": {
        "en": "Sorry, I didn't catch that. Could you say it again?",
        "hinglish": "Sorry, samajh nahi aaya. Aap dobara bolenge?",
        "hi": "माफ़ कीजिए, समझ नहीं आया। आप दोबारा बोलेंगे?",
    },
}


def line(name: str, lang: str, script: str = "latin", gender: str = "female") -> str:
    """A fixed line. The first-person Hindi is written feminine; for a male profile it is converted (persona.masculinize)."""
    return persona.for_gender(_T[name][_key(lang, script)], gender)
