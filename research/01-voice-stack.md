# 01 — Real-time voice stack for Sara (browser call, Hindi / Hinglish / Indian English)

Researched 2026-12-14 from vendor docs and pages. Vendor numbers are **vendor-reported** unless stated otherwise. Anything marked **UNVERIFIED** could not be confirmed on a primary source. Prices exclude GST and taxes.

---

## TL;DR — recommendation

| | Primary | Fallback (swap one service, same pipeline) |
|---|---|---|
| Orchestration | **Pipecat** (Python) + **SmallWebRTCTransport**, run in the **same process / FastAPI app as the chat backend** | same |
| STT | **Sarvam `saaras:v4`** via `SarvamRealtimeSTTService`, `mode="codemix"`, `stream_type="fast"` | **Deepgram Flux Multilingual** (`flux-general-multi`, has built-in turn detection, $200 free credit), or Soniox `stt-rt-v6` |
| LLM | the **same Sara brain/prompt/memory as chat**, plus a voice-style suffix (short, spoken, no lists, numbers pre-verbalised) | same |
| TTS | **Sarvam `bulbul:v4-flash`** (Indian persona voices, <250 ms TTFA claimed, ₹2/1K chars) | **ElevenLabs Flash v2.5** (~100 ms, Hindi) or **Cartesia Sonic-3.6** (native Hinglish, Roman-script Hindi) |
| VAD / turns / barge-in | Silero VAD (local) + **Smart Turn v3.2** (local, 8 MB, Hindi in its 23 languages) + min-words start strategy so "haan/achha" don't interrupt | Flux's own end-of-turn events |
| Metrics | `enable_metrics=True` + `UserBotLatencyObserver` (per-service TTFB + breakdown timeline) | same |

**Why:** (1) Clone-to-call in <10 min: SmallWebRTC needs **no account, no media server, no keys** — the only keys are the speech/LLM vendors'. LiveKit needs either a Cloud account or a locally installed `livekit-server` plus a token endpoint and a separate frontend. (2) "One Sara": a cascaded pipeline (STT → *your* LLM → TTS) inside the chat backend means voice turns are just more messages in the same thread, using the same memory, tools, EMI calculator and grounding. Speech-to-speech models would need a second prompt/tool surface and transcript sync. (3) Sarvam is the only vendor built for Indian code-mixed speech end to end (STT `codemix` mode + Indian TTS voices + rupee/number normalisation) and Pipecat ships first-party Sarvam services. (4) Pipecat gives the per-stage latency breakdown the brief asks for out of the box.

**Main risk:** Sarvam realtime streaming may need "realtime streaming access" on the account (the LiveKit plugin docs say so), and ₹100 of free credit is small. Mitigation: the fallback swap (Deepgram Flux + ElevenLabs/Cartesia) is one class change each. Validate both on day 1 with 5 recorded Hinglish utterances.

---

## 1. Orchestration frameworks

| | **Pipecat + SmallWebRTC** | **Pipecat + Daily** | **LiveKit Agents (Python)** | **Raw WebSocket (DIY)** |
|---|---|---|---|---|
| Account needed for transport | **No** — "No API keys are required", P2P WebRTC; default in all Pipecat quickstarts [P1][P2] | Daily account + key | LiveKit Cloud project (free Build plan) **or** self-host `livekit-server --dev` (brew/curl install; devkey/secret; :7880) [L1][L2] | No |
| Clone → running | `uv add "pipecat-ai[webrtc,sarvam,...]"`, `python bot.py -t webrtc`; the dev runner serves signalling + a web UI [P1] | +1 signup | Cloud: signup + 3 env vars + agent worker + frontend/token server. Self-host: extra binary install + token server. Cold start of deployed Build-plan agents can be 10–20 s [L3] | You build echo cancellation (browser AEC works with getUserMedia), jitter, VAD, interruption, Opus/PCM framing |
| Turn detection | Silero VAD + **Smart Turn v3.2** (open, local CPU, 23 languages **incl. Hindi** and Marathi, ~10–65 ms, 8 MB int8) [P3] | same | **Multimodal turn detector** `v1` (LiveKit Inference, cloud) / `v1-mini` (local CPU, 310–340 MB); 14 languages **incl. Hindi**. The text model is deprecated [L4] | DIY |
| Barge-in | Built in (VAD → interrupt; start strategies like `MinWordsUserTurnStartStrategy` filter backchannels) [S1] | same | **Adaptive interruption handling** (rejects 51% of VAD barge-ins, 86% precision / 100% recall at 500 ms overlap; free on Cloud, counts against a dev allowance when self-hosted). Also `false_interruption_timeout` (2 s) + `resume_false_interruption` [L5] | DIY |
| Latency metrics | `enable_metrics=True` → TTFB + processing time per service; `UserBotLatencyObserver` emits `on_latency_breakdown` with a per-stage timeline [P4] | same | Has per-stage metrics events (EOU delay, STT, LLM TTFT, TTS TTFB) — **not re-verified this session** | DIY |
| Sarvam support | `SarvamRealtimeSTTService` (since 1.8.0), `SarvamTTSService` (`bulbul:v4-flash` since 1.13.0); guide assumes ≥1.18 [S1] | same | `livekit-agents[sarvam]~=1.8`: `STTRealtime` (Python only, default `saaras:v3-realtime`, **no auto-reconnect**) + TTS plugin [L6] | DIY |

**Verdict:** Pipecat + SmallWebRTC has the least setup friction, and it can mount on the same FastAPI app as the chat API (one process = one memory store). LiveKit has better turn-taking models (adaptive interruption), but the best ones are cloud-served and the setup has more moving parts. Note: SmallWebRTC on localhost needs no STUN/TURN. Across networks or in Docker-on-macOS you need TURN [P1]. Keep the demo on localhost.

---

## 2. Streaming STT for Hindi / Hinglish / Indian English

| Vendor / model | Hindi + code-switch | Hinglish output script | Streaming latency (vendor) | Price | Free credit |
|---|---|---|---|---|---|
| **Sarvam `saaras:v4`** (current default; v3 legacy) [S2] | Built for Indic; 23 languages incl. Indian English; `mode`: transcribe / translate / verbatim / **translit** / **codemix** | `codemix`: "मेरा phone number है 9840950950" (Indic in Devanagari, English in Latin). `translit`: "mera phone number hai …" (all Roman) [S2] | "<150 ms TTFT (fast mode)" marketing [S3]. Sarvam's own Pipecat test: end-of-turn ≈1.31 s after speech end at `silence_duration_ms=500` [S1] | **₹0.49/min** PAYG (REST, realtime, batch alike) [S4] | **₹100** on signup, never expires [S4] |
| **Deepgram Flux Multilingual** `flux-general-multi` (GA 2026-04-29) [D1] | 10 languages incl. Hindi; turn detection + mid-call switching built in | **UNVERIFIED** (expect Devanagari for Hindi) | Vendor claims only | **$0.0078/min** streaming [D2] | **$200**, no card [D2] |
| **Deepgram Nova-3** `language=multi` | Code-switching incl. Hindi; Feb 2026 update reduced word drops on mixed speech [D3] | UNVERIFIED | — | $0.0058/min (promo; list $0.0092) [D2] | $200 |
| **Soniox `stt-rt-v6`** | Auto language ID, follows Hindi↔English switches mid-sentence, per-token language tags; "end of thought" endpointing [X1] | Examples show Devanagari + Latin IDs; no script option documented | "low latency" (no number) | **$0.12/hr** realtime [X1] | Not stated |
| **ElevenLabs Scribe v2 Realtime / v3 Live** | 90+ languages incl. Hindi | UNVERIFIED | ~150 ms [E1] | $0.22/hr [E2] | 2.5 h realtime on free tier [E2] |
| **AssemblyAI** | Universal-Streaming Multilingual has **no Hindi**. Hindi only in Universal-3.5 Pro Streaming (**preview**) [A1] | — | — | — | — |
| **Google Chirp 3** (STT v2 `StreamingRecognize`) | hi-IN listed; **streaming support for hi-IN UNVERIFIED**, regions limited [G1] | — | none published | — | GCP setup friction |
| **OpenAI `gpt-realtime-whisper` / `gpt-transcribe`** | Multilingual; Hindi quality UNVERIFIED | — | — | ~$0.017/min (third-party figure, UNVERIFIED) [O3] | — |

Notes:
- No independent Hinglish WER benchmark found. Soniox and Deepgram Hindi comparisons are vendor marketing. **Run your own 10-utterance check** (Indian English, pure Hindi, Hinglish with a ₹ amount and an EMI question).
- **Script choice matters downstream.** Sarvam `codemix` gives Devanagari + Latin, which is the best LLM input and is also what Bulbul TTS wants ("Always use native script for Indic words" [S5]). For the **chat UI**, users will type Roman Hinglish. Store whatever came in; the LLM reads both. Optionally render voice transcripts in the chat thread via `translit`. That costs a second pass, so don't do it for the take-home.

---

## 3. TTS for Hindi / Hinglish

| Vendor / model | Indian voice / Hinglish | Roman-script Hinglish input | Numbers / ₹ | TTFB (vendor) | Price | Free |
|---|---|---|---|---|---|---|
| **Sarvam `bulbul:v4-flash`** (2026-10-13) [S6] | 200+ persona voices (e.g. `ishita_hi_*`, `simran_en_*`); handles code-mixed Hindi + English [S5] | **Degrades quality — use native script for Indic words** [S5] | "Real-time contextual text normalisation" for amounts, dates, PAN, etc. (demos only, no metrics) [S6] | **<250 ms TTFA**, ~40% faster than v3 [S6] | **₹2/1K chars** [S4] | shared ₹100 |
| Sarvam `bulbul:v3` | 30+/37 speakers | same caveat | — | <250 ms (older pages) | ₹3/1K | — |
| **ElevenLabs Flash v2.5** / **v4 Turbo** | Hindi supported (Flash = Multilingual v2 languages + 3) [E3] | UNVERIFIED for Roman Hinglish | Flash does **not** normalise numbers/currency by default (`apply_text_normalization="on"` costs latency); ElevenLabs recommends having the LLM normalise [E3] | ~100 ms median (model only) [E3] | Flash $0.04/1K chars [E2] | 20K Flash chars [E2] |
| **Cartesia Sonic-3.6** (Aug 2026) | Native Hinglish, code-switches mid-sentence; voices such as "Meera (Hinglish)" [C1][C2] | **Yes** — "expanded support for Hindi transcripts written in Latin script" [C2] | Claims clear "rupee amounts" (sample uses "Rs. 2349") [C1] | "sub-90 ms" [C1] | **UNVERIFIED** (pricing page not retrieved) | UNVERIFIED |
| Google Chirp3-HD hi-IN / Azure hi-IN neural | Exist; not researched in depth (GCP/Azure setup friction for a 10-min clone) | — | — | — | — | — |

**Can they read mixed Roman Hinglish naturally?** Only Cartesia documents Roman-script Hindi explicitly. Sarvam says Roman input lowers quality. So with Sarvam the **voice-mode LLM output should be Devanagari for Hindi words + Latin for English words**, which an LLM can be prompted to do reliably. Either way, **verbalise numbers in the LLM/post-processor** ("₹25,000" → "पच्चीस हज़ार रुपये", "8.5%" → "साढ़े आठ प्रतिशत") rather than trusting TTS normalisation. That is deterministic, testable, and it fits the brief's "what you trust the model to do" note.

---

## 4. Speech-to-speech alternatives

| | OpenAI Realtime | OpenAI GPT-Live | Gemini Live |
|---|---|---|---|
| Current models | `gpt-realtime` (deprecated), `gpt-realtime-2` (deprecated, shuts down 2027-06-01 → move to `gpt-realtime-2.1`) [O1][O2] | `gpt-live-1`: voice session plus delegation to a backend model/tools via Responses API [O3] | `gemini-4-live` recommended; `gemini-3.8-live` stable prev-gen; `gemini-transcribe-live-1` [G2] |
| Price | gpt-realtime-2: audio $32 in / $64 out per 1M tokens; text $4 / $24 [O2] (user audio ≈1 token/100 ms, assistant ≈1 token/50 ms [O3]) → roughly **$0.02/min in + $0.08/min out** (derived estimate) | Per-second active/standby rates (figure not on page; third-party $0.05/min, UNVERIFIED) | **UNVERIFIED** for Gemini 4 Live |
| Tool calling | Yes [O2] | Yes, through the backend | Yes, async non-blocking by default [G3] |
| Hindi / Hinglish | No Hindi quality data on model pages (**UNVERIFIED**) | UNVERIFIED | hi-IN in the locale list [G4]; quality UNVERIFIED |
| Latency | No official TTFA number published [O3] | — | none published |

**Shared memory / grounding:** S2S makes "one Sara" **harder** for this brief. You would have to (a) duplicate Sara's prompt, memory injection and tools into a second model with a different prompt dialect, (b) sync the S2S transcript (which you don't fully control) back into the chat thread, (c) give up deterministic number verbalisation and per-stage latency visibility (one opaque box, so "show where time goes" collapses to one number), and (d) pay several times more per minute. **Easier** parts: barge-in, prosody and latency come free. GPT-Live's "voice front, your backend brain" pattern is the closest fit and is worth a "with more time" mention. Not recommended as primary.

---

## 5. Semantic turn detection for Hindi

| Model | Hindi? | Runs | Notes |
|---|---|---|---|
| **Pipecat Smart Turn v3.2** | **Yes** (23 languages incl. Hindi, Marathi, Bengali) [P3] | Local CPU, 8 MB, ~10–65 ms | Audio-based (Whisper-tiny encoder), so it should be script-agnostic for Hinglish. Hinglish accuracy not benchmarked. A community fine-tune "smart-turn-hinglish" exists [P5] (UNVERIFIED quality) |
| **LiveKit multimodal turn detector** `v1` / `v1-mini` | Yes (14 languages) [L4] | `v1` cloud (LiveKit Inference), `v1-mini` local CPU | Code-switching not documented |
| LiveKit text `MultilingualModel` | Yes | Local | **Deprecated**, removed in SDK 2.0 [L4] |
| Deepgram Flux | Yes (in its 10 languages) [D1] | Vendor-side | Turn events come with the STT stream |
| Sarvam server VAD (`endpointing="vad"`) | Yes | Vendor-side | Silence-based. The guide warns against stacking a Pipecat VAD analyzer on top (it held turns open ~0.8 s) [S1] |

**Practical choice:** Sarvam STT with Pipecat's local Silero VAD (for fast barge-in) + Smart Turn v3.2 (end-of-turn), with Sarvam's VAD signals off. Or the reverse (Sarvam VAD on, no local turn analyzer). Pick by measurement on day 1, because Sarvam's guide recommends against double VAD. **UNVERIFIED** which combination is faster for Hinglish.

---

## 6. Latency budget and how to measure it

Published reference points:
- Twilio (Nov 2025) cascaded **targets**: mouth-to-ear median **~1,115 ms**; STT 350 ms, LLM TTFT 375 ms, TTS TTFB 100 ms [B1].
- HF "Voice Agent Latency Playbook" (Mar 2026, LiveKit + Nova-3), **measured** p50: EOU detection 554 ms, LLM TTFT 566 ms, TTS TTFB 243 ms → perceived **~1.39 s p50 / 3.38 s p95**. Tool-call turns added ~1 s [B2].
- Cekura Benchmark v1 (Oct 2026): mean turn time **1.27–3.08 s** across 8 configs (via search summary) [B3].
- Sarvam's own Pipecat test: end-of-turn ~1.31 s after speech end at 500 ms silence. `reasoning_effort="none"` cut first spoken token from 8.9 s to 0.3 s [S1].

**Proposed definition of "fast enough" for Sara** (end of user speech → first Sara audio at the browser):
- **p50 ≤ 1.2 s, p90 ≤ 2.0 s**; stretch p50 ~0.8 s. Humans gap ~200–500 ms, and >1.5 s starts to sound like "hello?" territory.

| Stage | Budget | How to measure (Pipecat) |
|---|---|---|
| End-of-speech → turn committed (VAD stop + Smart Turn) | 250–500 ms | `UserStoppedSpeaking` timestamp vs. user-turn-end frame |
| STT final after commit | 50–200 ms | STT service TTFB metric |
| LLM TTFT (first token, no reasoning, memory prefetched) | 300–500 ms | LLM TTFB metric |
| First sentence aggregation | 0–150 ms | breakdown "text aggregation" contribution [P4] |
| TTS TTFB | 100–250 ms | TTS TTFB metric |
| Transport + playout (WebRTC jitter buffer) | 50–120 ms | browser: `RTCPeerConnection.getStats()` / client-side "bot started speaking" event minus local VAD stop |
| **Total** | **~0.8–1.7 s** | `UserBotLatencyObserver.on_latency_breakdown` → log JSON per turn → p50/p90 table in the latency report |

Levers: no-reasoning / fast LLM for voice, prefetch memory at call start (not per turn), stream LLM → TTS by sentence (`min_buffer_size` ~30 on Sarvam TTS; the default is 50 [S1]), keep TTS sample rate equal to transport rate [S1], filler/backchannel only for tool calls (EMI calculation is local, so no filler needed).

---

## 7. Known failure modes (Hindi voice agents) and mitigations

| Failure | Mitigation |
|---|---|
| **Numbers / ₹ / lakh-crore**: "pachees hazaar" vs "25,000" vs "25 thousand". TTS misreads "₹2,50,000", "8.5%", "EMI", decimals before magnitude words [N1][N2] | STT side: normalise spoken numbers to digits before the EMI tool (LLM extracts → deterministic parser; confirm amount back to the user). TTS side: deterministic verbaliser (Indian grouping, lakh/crore, "साढ़े", paise) before TTS. Acronyms: "EMI" → "ई-एम-आई", "GST" → "जी-एस-टी" |
| **Script mixing**: STT Devanagari + Latin, chat Roman, LLM drifts into pure Hindi or English | Store raw text. Language-mirroring rule in the prompt. Voice output in codemix script for Sarvam TTS. Unit test: a Hinglish input must not get a shuddh-Hindi reply |
| **Backchannels "haan", "achha", "hmm" cause false barge-in** | `MinWordsUserTurnStartStrategy` as the only start strategy (min_words 2–3) [S1]; raise `min_speech_duration_ms` against coughs/clicks [S1]; LiveKit equivalent: adaptive interruption [L5] |
| **Echo / speaker playback triggers barge-in** | Browser `getUserMedia({echoCancellation:true, noiseSuppression:true})`; test on laptop speakers, not just headphones |
| **Background noise (fans, traffic)**: Silero not tuned for Indian ambience [S1] | Raise VAD confidence; noise-suppression constraint; record in a noisy room as a test case |
| **"Hello?" into silence / long pauses mid-sentence** | Smart Turn holds the turn on incomplete prosody. Idle timer: after ~6–8 s of silence say "Main yahin hoon…", hang up after a second prompt. Treat a bare "hello?" during bot speech as an interrupt plus "haan, sun rahi hoon" |
| **Interrupted reply corrupts memory** | Commit only the **spoken** portion of an interrupted bot turn to the shared thread (Pipecat context aggregators track this). Otherwise chat "remembers" things the user never heard |
| **Sarvam socket drops silently** | Legacy `SarvamSTTService` stops transcribing with no recovery. LiveKit `STTRealtime` doesn't auto-reconnect [S1][L6]. Use the realtime service + `ProcessorUnusablePolicy.END` + an on-screen "reconnect" |
| **Reasoning LLM tokens add seconds** | Disable reasoning for voice turns (8.9 s → 0.3 s in Sarvam's test) [S1] |
| **Proper nouns / shop names misrecognised** | Keyword/context biasing where supported (UNVERIFIED for Sarvam v4); confirm-back for names |

---

## Setup steps (primary stack)

```bash
# server (same app as chat API)
uv add "pipecat-ai[webrtc,sarvam,silero]>=1.18"   # + your LLM extra; smart-turn ships with pipecat (LocalSmartTurnAnalyzerV3)
export SARVAM_API_KEY=...        # dashboard.sarvam.ai, ₹100 free credit
python bot.py -t webrtc          # Pipecat dev runner: signalling + web client on localhost
```
Pipeline: `transport.input() → SarvamRealtimeSTTService(model="saaras:v4", mode="codemix", stream_type="fast") → user aggregator (Smart Turn v3.2, MinWords start) → Sara LLM (shared memory/thread) → number/acronym verbaliser → SarvamTTSService(model="bulbul:v4-flash", min_buffer_size=30) → transport.output()`, with `PipelineParams(enable_metrics=True)` and `UserBotLatencyObserver`. For your own UI instead of the runner's, use `@pipecat-ai/client-js` + `@pipecat-ai/small-webrtc-transport` pointing at `/api/offer` [P2]. **UNVERIFIED:** exact class/param names for Pipecat ≥1.18 — check `reference-server.pipecat.ai` when coding.

Fallback swap: `DeepgramFluxSTTService` (model `flux-general-multi`) and/or `ElevenLabsTTSService(model="eleven_flash_v2_5")` / `CartesiaTTSService` (Sonic-3.6). **Class names UNVERIFIED.**

---

## Cost estimate (take-home test volume)

Assume ~40 test calls × ~4 min = **~160 call-minutes**, with Sara speaking ~40% of the time at ~15 chars/s ≈ **~58K TTS chars**.

| Stack | STT | TTS | Total | Covered by free credit? |
|---|---|---|---|---|
| Sarvam + Sarvam | 160 × ₹0.49 = ₹78 | 58 × ₹2 = ₹116 | **≈ ₹195 (~$2.3)** | ₹100 free; top up ~₹100–500 |
| Deepgram Flux + ElevenLabs Flash | 160 × $0.0078 = $1.25 | 58 × $0.04 = $2.3 | **≈ $3.6** | STT yes ($200); TTS partly (20K free chars) |
| Soniox + Cartesia | 2.7 h × $0.12 = $0.32 | UNVERIFIED | — | — |
| OpenAI gpt-realtime-2 (S2S) | ~$0.10/min derived | — | **≈ $16** | No |

LLM cost is separate and shared with chat (it depends on your model choice, not on voice).

---

## Sources

- [P1] Pipecat SmallWebRTC transport (server) — https://docs.pipecat.ai/server/services/transport/small-webrtc
- [P2] Pipecat: choosing a transport / JS SmallWebRTC client — https://docs.pipecat.ai/client/concepts/choosing-a-transport , https://docs.pipecat.ai/client/js/transports/small-webrtc
- [P3] Smart Turn README (v3.2, 23 languages incl. Hindi, latency, size) — https://github.com/pipecat-ai/smart-turn (raw: https://raw.githubusercontent.com/pipecat-ai/smart-turn/main/README.md)
- [P4] Pipecat metrics + UserBotLatencyObserver — https://docs.pipecat.ai/guides/fundamentals/metrics , https://docs.pipecat.ai/server/utilities/observers/user-bot-latency-observer
- [P5] Community Smart Turn Hinglish model — https://huggingface.co/abhishek-040010/smart-turn-hinglish
- [L1] LiveKit local dev server — https://docs.livekit.io/home/self-hosting/local
- [L2] LiveKit pricing (Build plan: 1,000 agent session min/month, $2.50 inference credit) — https://livekit.com/pricing , https://docs.livekit.io/deploy/admin/quotas-and-limits/
- [L3] LiveKit Build-plan cold start 10–20 s — https://docs.livekit.io/deploy/admin/quotas-and-limits/
- [L4] LiveKit turn detector (multimodal v1 / v1-mini, languages, text model deprecated) — https://docs.livekit.io/agents/logic/turns/turn-detector
- [L5] LiveKit adaptive interruption handling — https://docs.livekit.io/agents/logic/turns/adaptive-interruption-handling/ , https://livekit.com/blog/adaptive-interruption-handling
- [L6] LiveKit Sarvam STT plugin — https://docs.livekit.io/agents/models/stt/sarvam
- [S1] Sarvam Pipecat production guide (config, latency numbers, pitfalls) — https://docs.sarvam.ai/api/integration/pipecat-production-guide
- [S2] Sarvam Saaras models (v4 default, modes, codemix example) — https://docs.sarvam.ai/api/getting-started/models/saaras
- [S3] Sarvam STT marketing (<150 ms) — https://www.sarvam.ai/speech-to-text
- [S4] Sarvam pricing (STT ₹0.49/min, Bulbul v4 Flash ₹2/1K, ₹100 free) — https://docs.sarvam.ai/api/pricing
- [S5] Sarvam Bulbul models (v4-flash, speakers, native-script advice, limits) — https://docs.sarvam.ai/api/getting-started/models/bulbul
- [S6] Bulbul V4 Flash launch (2026-10-13, <250 ms TTFA) — https://www.sarvam.ai/blogs/bulbul-v4-flash/
- Sarvam changelog (Bulbul v3 EOL on Sarvam Voice Agents 2026-11-30; Saaras v4 word timestamps) — https://docs.sarvam.ai/changelog
- [D1] Deepgram Flux Multilingual launch — https://deepgram.com/blog/introducing-flux-multilingual , https://developers.deepgram.com/changelog/2026/4/15
- [D2] Deepgram pricing ($200 credit, Flux multi $0.0078/min, Nova-3 multi $0.0058 promo) — https://deepgram.com/pricing
- [D3] Deepgram code-switching docs / Hinglish blog — https://developers.deepgram.com/docs/multilingual-code-switching , https://deepgram.com/blog/hinglish-voice-ai-speech-recognition
- [X1] Soniox Hindi page (stt-rt-v6, $0.12/h, code-switching) — https://soniox.com/speech-to-text/hindi
- [E1] ElevenLabs realtime STT — https://elevenlabs.io/realtime-speech-to-text
- [E2] ElevenLabs API pricing — https://elevenlabs.io/pricing/api
- [E3] ElevenLabs models (Hindi support, latency, normalisation) — https://elevenlabs.io/docs/overview/models
- [A1] AssemblyAI streaming languages — https://www.assemblyai.com/docs/faq/language-support-for-real-time-transcription.md
- [G1] Google Chirp 3 — https://docs.cloud.google.com/speech-to-text/docs/models/chirp-3
- [G2] Gemini models list (Gemini 4 Live etc.) — https://aistudio.google.com/docs/models
- [G3] Gemini Live API guide (async function calling) — https://ai.google.dev/gemini-api/docs/live-guide
- [G4] Firebase Live API languages (hi-IN) — https://firebase.google.com/docs/ai-logic/live-api/limits-and-specs
- [O1] OpenAI gpt-realtime model page (deprecated) — https://developers.openai.com/api/docs/models/gpt-realtime
- [O2] OpenAI gpt-realtime-2 model page (pricing, shutdown 2027-06-01) — https://developers.openai.com/api/docs/models/gpt-realtime-2
- [O3] OpenAI voice latency & cost guide (GPT-Live, token rates per audio duration) — https://developers.openai.com/api/docs/guides/voice-latency-cost
- [C1] Cartesia India page — https://www.cartesia.ai/india
- [C2] Cartesia Sonic-3.6 — https://cartesia.ai/blog/sonic-3.6/ , https://docs.cartesia.ai/build-with-cartesia/tts-models/latest.md
- [B1] Twilio core latency guide — https://www.twilio.com/en-us/blog/developers/best-practices/guide-core-latency-ai-voice-agents
- [B2] HF Voice Agent Latency Playbook — https://huggingface.co/blog/dvalle08/voice-agent-latency-playbook
- [B3] Voice AI latency benchmarks (Cekura/Telnyx summaries) — https://telnyx.com/resources/voice-ai-latency-benchmark
- [N1] Cartesia text normalisation (Indian grouping) — https://docs.cartesia.ai/build-with-cartesia/capability-guides/text-normalization
- [N2] Indian numbering system — https://en.wikipedia.org/wiki/Indian_numbering_system

### Not verified / open questions
- Whether a fresh Sarvam account gets realtime-streaming access without a paid plan (the LiveKit plugin docs say it "requires a Sarvam subscription with realtime streaming access").
- Independent Hinglish WER for any vendor. Roman-script Hinglish quality on Bulbul v4-flash and ElevenLabs.
- Cartesia Sonic-3.6 price; Gemini 4 Live price, latency and Hindi quality; gpt-realtime-2.1 price.
- Chirp 3 hi-IN streaming availability.
- Exact Pipecat ≥1.18 class names for Deepgram Flux / Smart Turn wiring.
