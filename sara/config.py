"""Settings. Everything tunable lives here and nowhere else."""
from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Tiny .env reader (no dependency). Real environment variables win."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.split("#", 1)[0].strip().strip('"').strip("'")
        if v and k.strip() not in os.environ:
            os.environ[k.strip()] = v


@dataclass(frozen=True)
class Settings:
    db_path: str = str(ROOT / "data" / "sara.db")
    kb_path: str = str(ROOT / "kb" / "facts.yaml")

    # LLM
    llm: str = "auto"                     # auto | anthropic | openai | offline  (auto = anthropic if credentials, else openai if a key, else offline demo)
    model: str = "claude-haiku-5-5"
    thinking: str = "adaptive"            # adaptive | disabled
    effort: str = "low"
    max_tokens: int = 300                 # generous: length is enforced by the guard, not by truncation
    extractor_model: str = "claude-haiku-5-5"
    openai_model: str = "gpt-6-luna"      # cheapest GPT-6 that supports tool calling on Chat Completions ($0.10 / $0.50 per 1M tokens)
    openai_voice_model: str = ""          # optional faster model for calls only (measured first-sentence p50: gpt-4.1-mini 0.62 s, luna 0.97 s)
    openai_effort: str = "none"           # Chat Completions allows tool calls only with reasoning off; "" = omit the parameter (non-reasoning models)
    openai_budget_usd: float = 0.80       # hard stop for this process (the key itself has a $1 limit)
    judge_model: str = "claude-sonnet-5-5"     # a different, stronger model grades tone; it never grades facts

    # Inference resilience (ResilientLLM). Deadlines are on the FIRST event: once output has reached the caller nothing is retried.
    resilient: bool = True
    fallback_model: str = ""              # "" = a failed/slow attempt is retried on the same model; set to fail over to another
    llm_attempts: int = 2
    llm_first_event_s_voice: float = 4.0
    llm_first_event_s_chat: float = 12.0
    llm_hedge_after_s: float = 1.5        # voice: start a second attempt alongside the first if no first event by now (0 = off); first to answer wins
    llm_hedge_after_s_chat: float = 5.0   # chat is not a live call, so it waits longer before spending a second request
    llm_stall_s_voice: float = 6.0        # max silence between events mid-stream
    llm_stall_s_chat: float = 20.0
    llm_backoff_s: float = 0.15
    llm_json_timeout_s: float = 20.0

    # Reply shape (single source of truth: used by BOTH the prompt and the guard)
    max_sentences_chat: int = 3
    max_sentences_voice: int = 2

    # Conversation window
    history_events: int = 40

    # Overlap handling (chat)
    debounce_s: float = 1.2               # quiet time before Sara starts replying
    debounce_max_s: float = 4.0           # never wait longer than this from the first pending message
    max_restarts: int = 2                 # after this many cancels, a turn is no longer cancellable

    # Language
    lang_switch_streak: int = 2           # consecutive turns in a new language before Sara switches

    # Voice
    stt: str = "sarvam"
    tts: str = "sarvam"
    stt_impl: str = "legacy"              # legacy (finals only; measured fastest + steadiest here) | realtime (Sarvam's streaming class, partials we do not use)
    stt_endpointing: str = "manual"       # manual: our VAD + Smart Turn mark boundaries | vad: Sarvam's server VAD decides (realtime only)
    stt_silence_ms: int = 0               # realtime + endpointing=vad: Sarvam's end-of-speech silence (0 = their default, 1000 ms)
    stt_keyterms: tuple[str, ...] = ()    # OFF. A bias list ("EMI", "GST", "MSME") made the recogniser WRITE those words over unclear audio: a caller who never said EMI got EMI
    stt_mode: str = "codemix"             # Hindi in Devanagari + English words in Latin: closest to how Hinglish is spoken
    stt_stream: str = "fast"              # fast | balanced | simulated   (fast = lowest-latency partials)
    stt_model: str = "saaras:v4"
    tts_model: str = "bulbul:v3"          # v4-flash is faster; its speaker list is not published in the SDK, so v3 is the verified default
    tts_voice: str = "priya"              # the voice of a profile that speaks as a woman (the default)
    generate_titles: bool = True          # the model names a chat after its first exchange (one tiny extra call)
    tts_voice_male: str = "shubh"         # the voice of a profile that speaks as a man (a bulbul:v3 male speaker)
    tts_language: str = "hi-IN"           # hi-IN reads Hinglish and English; per-utterance switching is not wired
    tts_min_buffer: int = 30              # chars buffered before synthesis starts (Sarvam default 50; lower = earlier first audio)
    smart_turn: bool = False              # measured: Smart Turn v3.2 split a paused Hinglish sentence into fragments in 3/3 runs; a plain 0.8 s silence did not (docs/latency-report.md)
    vad_stop_s: float = 0.5               # a pause this long closes a speech SEGMENT sent to STT (was 0.2: real Hinglish pauses chopped sentences into "Yar." "Yes.")
    eot_silence_s: float = 0.5            # without Smart Turn: further silence (after vad_stop_s) before Sara answers; total ~1.0 s from the last sound
    idle_checkin_s: float = 10.0          # was 7: people think, and a check-in over a thinker is the worst moment
    idle_hangup_s: float = 15.0
    barge_in_confirm_s: float = 0.3       # voice must last this long beyond the VAD start (~0.2 s) before Sara is cut off
    patience_s: float = 1.2               # a half sentence ("...EMI का", "...pooochna hai ki") waits this much longer for the rest
    false_interrupt_s: float = 3.0        # interrupted, then silence this long with no words: she picks up where she left off
    echo_guard: bool = True               # ignore a transcript that is mostly Sara's own words coming back through the speakers
    llm_filler_after_s: float = 1.5

    # Server
    host: str = "127.0.0.1"
    port: int = 8000

    def with_(self, **kw) -> "Settings":
        return replace(self, **kw)


def ensure_ca_bundle() -> str:
    """python.org builds of Python on macOS ship without a system CA bundle, so every websocket to Sarvam fails with
    CERTIFICATE_VERIFY_FAILED (plain HTTP clients hide this because they bundle certifi). Point OpenSSL at certifi
    when the default store is missing. Returns where trust comes from, for `doctor`."""
    import ssl
    if os.environ.get("SSL_CERT_FILE"):
        return "SSL_CERT_FILE"
    vp = ssl.get_default_verify_paths()
    if (vp.cafile and os.path.exists(vp.cafile)) or (vp.capath and os.path.isdir(vp.capath)):
        return "system"
    try:
        import certifi
        os.environ["SSL_CERT_FILE"] = certifi.where()
        return "certifi"
    except ImportError:
        return "none"


def load_settings(**overrides) -> Settings:
    _load_dotenv(ROOT / ".env")
    ensure_ca_bundle()
    env = os.environ
    s = Settings(
        db_path=env.get("SARA_DB", Settings.db_path),
        llm=env.get("SARA_LLM", "auto"),
        model=env.get("SARA_MODEL", "claude-haiku-5-5"),
        thinking=env.get("SARA_THINKING", "adaptive"),
        judge_model=env.get("SARA_JUDGE_MODEL", "claude-sonnet-5-5"),
        effort=env.get("SARA_EFFORT", "low"),
        resilient=env.get("SARA_RESILIENT", "1") != "0",
        fallback_model=env.get("SARA_FALLBACK_MODEL", ""),            # "" = the default backup for the active provider; "none" = no backup
        openai_model=env.get("SARA_OPENAI_MODEL", "gpt-6-luna"),
        openai_voice_model=env.get("SARA_OPENAI_VOICE_MODEL", ""),
        openai_effort=env.get("SARA_OPENAI_EFFORT", "none"),
        openai_budget_usd=float(env.get("SARA_OPENAI_BUDGET_USD", "0.80")),
        llm_hedge_after_s=float(env.get("SARA_HEDGE_AFTER_S", "1.5")),
        llm_hedge_after_s_chat=float(env.get("SARA_HEDGE_AFTER_S_CHAT", "5.0")),
        debounce_s=float(env.get("SARA_DEBOUNCE_S", "1.2")),
        stt=env.get("SARA_STT", "sarvam"),
        tts=env.get("SARA_TTS", "sarvam"),
        stt_impl=env.get("SARA_STT_IMPL", "legacy"),
        stt_endpointing=env.get("SARA_STT_ENDPOINTING", "manual"),
        stt_silence_ms=int(env.get("SARA_STT_SILENCE_MS", "0")),
        stt_keyterms=tuple(x.strip() for x in env.get("SARA_STT_KEYTERMS", "").split(",") if x.strip() and x.strip() != "none"),
        barge_in_confirm_s=float(env.get("SARA_BARGE_IN_CONFIRM_S", "0.3")),
        patience_s=float(env.get("SARA_PATIENCE_S", "1.2")),
        echo_guard=env.get("SARA_ECHO_GUARD", "1") != "0",
        stt_mode=env.get("SARA_STT_MODE", "codemix"),
        stt_stream=env.get("SARA_STT_STREAM", "fast"),
        stt_model=env.get("SARA_STT_MODEL", "saaras:v4"),
        tts_model=env.get("SARA_TTS_MODEL", "bulbul:v3"),
        tts_voice=env.get("SARA_TTS_VOICE", "priya"),
        tts_voice_male=env.get("SARA_TTS_VOICE_MALE", "shubh"),
        generate_titles=env.get("SARA_TITLES", "1") not in ("0", "false", "no"),
        tts_language=env.get("SARA_TTS_LANGUAGE", "hi-IN"),
        tts_min_buffer=int(env.get("SARA_TTS_MIN_BUFFER", "30")),
        smart_turn=env.get("SARA_SMART_TURN", "0") == "1",
        eot_silence_s=float(env.get("SARA_EOT_S", "0.5")),
        vad_stop_s=float(env.get("SARA_VAD_STOP_S", "0.5")),
        idle_checkin_s=float(env.get("SARA_IDLE_CHECKIN_S", "10")),
        idle_hangup_s=float(env.get("SARA_IDLE_HANGUP_S", "15")),
        host=env.get("SARA_HOST", "127.0.0.1"),
        port=int(env.get("SARA_PORT", "8000")),
    )
    return replace(s, **overrides) if overrides else s
