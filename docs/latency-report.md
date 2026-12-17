# Latency report: the call

**Status: measured end to end with real Sarvam speech and a real model (OpenAI `gpt-6-luna`), headless, with a synthetic caller. Claude was not
measured (no credentials). The target is MISSED BADLY: counted from the caller's last sound, a plain turn takes about 2.3-3.1 s (median 2.7 s), not 1.2 s.**
**Correction:** every number on this page dated before the real-call fixes was timed from the VAD's "stopped" event, which fires after the VAD's own
silence window (0.2 s then), so it understated what a caller feels by that much. Stages now start at the caller's last sound. Server-side only; browser and
network add ~50-150 ms. n is small and the caller is one synthetic voice: read these as measurements of this setup, not a benchmark.

## What "latency" means here

The number a caller feels is **the caller stops talking → Sara's first audio**. It is the sum of stages, each
timestamped inside the call session and stored per turn in `turn_traces` (`sara latency-report` prints them):

| stage | mark → mark | who owns it | measured (chosen config, offline model) |
|---|---|---|---|
| end-of-turn | caller's last sound → turn confirmed | Silero VAD 0.5 s + 0.5 s silence timeout | **1.00 s** (it is the configured silence) |
| brain first sentence | turn confirmed → first guarded sentence | `Brain` (offline model) | **4-10 ms** |
| model first sentence | request → first guarded sentence | `gpt-6-luna` | **0.83-1.46 s** (plain turns); see below |
| TTS first audio | sentence handed to TTS → first audio | Sarvam `bulbul:v3` | **0.20-0.27 s typical; one 1.5 s outlier seen** |
| **total** | last sound → first audio | | **~1.2-1.4 s** with the offline model; **2.3-3.1 s with the real one** (next section) |

## With the real model in the loop (`gpt-6-luna`, counted from the caller's LAST SOUND)

| turn | last sound → first audio | where the time goes |
|---|---|---|
| plain ("Namaste Sara, kaise ho?"), n=3 | **3.11, 2.26, 2.67 s (median 2.67 s)** | 1.00 s end-of-turn (0.5 VAD + 0.5 silence) + 1.03-1.45 s model first sentence + 0.22-0.33 s TTS (one run's end-of-turn took 1.4 s) |
| EMI (tool call + read-back), measured earlier from the VAD-stop mark, so add ~0.2 s | 2.09-2.52 s as measured (about 2.3-2.7 s true) | first audio is the "Ek second, hisaab lagati hoon" filler; the read-back follows once the tool round trip finishes |

**Target (p50 ≤ 1.2 s) missed by ~1.5 s.** Three blocks: the 1.0 s of silence that decides a turn is over, the model's first sentence, and TTS. I tested the obvious
shortcut, 0.6 s of silence (`SARA_VAD_STOP_S=0.4 SARA_EOT_S=0.2`): it saves ~0.4 s and is fine at 0.35 s hesitations, but at 0.7 s pauses Sara jumped in 3-4 times per
sentence (1.0 s gave one reply). So 1.0 s stays. The model, first sentence at p50, real Sara prompt, 5 calls each, tools enabled:

| model | time to first token | to first sentence | note |
|---|---|---|---|
| `gpt-4.1-mini` (no reasoning) | 0.56 s (max 1.2) | **0.62 s** | fastest; assumed a flat rate the user never said until code forbade it, then passed |
| `gpt-5.4-nano` | 0.66 s | 0.86 s | not run through the eval |
| `gpt-5.4-mini` | 0.79 s | 0.96 s | not run through the eval |
| **`gpt-6-luna` (default)** | 0.93 s (max 1.2) | 0.97 s | 45/45 on the checks |
| `gpt-6.1-terra` | 1.77 s | 1.94 s | too slow for a call |

`SARA_OPENAI_VOICE_MODEL=gpt-4.1-mini` would cut about 0.35 s. **Not the default:** one run of evidence on correctness against 45/45 for luna, and correctness is weighted
higher. Hedging fired on about 2 of 12 voice turns. Not tried: speaking the first clause before the sentence ends (a possible 0.2-0.4 s), a streaming recogniser.

## Barge-in, measured on real audio (the caller talks over Sara; `scripts/voice_loopback.py --script bargein`, 3 runs)

Sara starts a long GST answer; the caller says "ruko ruko, pehle EMI batao..." 1.8 s after her first audio.

| | run 1 | run 2 | run 3 |
|---|---|---|---|
| interruption fires after the caller starts | 302 ms | 303 ms | 302 ms |
| her audio stops after it fires | 316 ms | 220 ms | 269 ms |
| her voice quiet after the caller began | 0.76 s | 1.08 s | 0.86 s |
| replies to the caller's question | **1** (merged) | **1** (merged, caller's words arrived as 2 pieces) | **1** |

**Before this fix barge-in did not work at all** (found from a person's real call, not from any test): Pipecat ignores a second "turn start" once VAD has opened the turn, so my
word-gated interruption never fired. Sara finished her whole reply over the caller, then answered each of their turns one by one.

## Hesitation, measured (a caller pausing between phrases; clips trimmed so the pause is exact; offline model; `--script hesitant`, 2 runs each)

| pause between phrases | old (VAD 0.2 s + 0.8 s) | **new default (VAD 0.5 s + 0.5 s + patience)** | faster (0.4 + 0.2) |
|---|---|---|---|
| 0.35 s ("umm") | 1 turn in 1 of 2 runs, 2 turns in the other | **1 turn, 1 reply in 2 of 2** | 1 turn, 1 reply in 2 of 2 |
| 0.7 s | not run | **1 reply (2-3 turns merged)** in 2 of 2 | 3-4 replies, jumps in repeatedly |
| 1.3 s | 4-5 replies, 3-4 cut off | 4 replies, 3 cut off | not run |

**A pause longer than ~1 s after a complete sentence still makes her start answering.** With merging and barge-in she yields and answers once, but she does start. Only the
"unfinished phrase" rule (a trailing "का", "कि", "aur"...) buys extra time. Smart Turn is the proper semantic answer; it failed my synthetic test and is untried on a human.

## How the defaults were chosen (3 runs per configuration, two caller utterances each)

The caller says: "Mujhe paanch lakh ka loan chahiye, barah percent pe, teen saal ke liye. EMI kitni hogi?" then
"Haan ji, sahi hai." A configuration is *right* when each utterance arrives as exactly one turn.

| configuration | runs right | caller-stops → audio, per turn | verdict |
|---|---|---|---|
| Smart Turn v3.2 + 0.2 s VAD (my original default) | **0 / 3** (5, 3 and 4 user turns for 2 utterances) | 0.46-0.48 s | fast only because Sara answered *fragments* ("500000 ka loan chahiye.") and talked over the caller. **Replaced.** |
| realtime STT + Sarvam VAD, 1000 ms silence | 3 / 3 | p50 1.56 s, max 2.50 s | right but slow |
| realtime STT + Sarvam VAD, 600 ms | 3 / 3 | p50 1.22 s, max 1.94 s | right, middle |
| **legacy STT + 0.8 s silence (default)** | **3 / 3** | **p50 1.04 s, max 1.10 s** | fastest and steadiest |
| same, 0.6 s | 2 / 3 | 0.81-0.85 s | one run fragmented |
| same, 0.45 s | 1 / 3 | 0.66-0.77 s | two runs fragmented |
| realtime STT + our VAD (manual endpointing) | 0 / 1 | n/a | a short VAD pause finalises a fragment inside Sarvam; "Namaste Sara, kaise ho?" came back as "Sesara." + "Hello." |

So the silence setting is a measured trade: every 0.1 s saved costs fragmentation. n=3 and one synthetic voice,
so treat the ordering as evidence, not a benchmark; Smart Turn may behave differently with real human pauses, which is
why `SARA_SMART_TURN=1` and `SARA_EOT_S` stay as switches. **Re-measure with a human caller before the demo.** (These rows used the offline stand-in, so they exclude the model's time.)

## Also verified in a real browser (headless Chrome, SmallWebRTC, fake microphone playing a Sarvam-voiced sentence)

Call connects; Sara greets; the sentence is transcribed whole ("नमस्ते Sara. मुझे अपने business के लिए loan के बारे में पूछना है।"),
answered, and the call appears in the same thread as chat; after silence she checks in once, then hangs up (about 40 s
after connecting). On the first run this found that she checked in forever and never hung up (fixed, regression-tested).

## Measured: the brain's own overhead

300 consecutive voice turns, history growing past 600 events (prompt window 40), instant scripted model, in-memory SQLite:

| | p50 | p90 | max |
|---|---|---|---|
| whole `run_turn` (prompt + guard + streaming + bookkeeping) | **2.9 ms** | 3.6 ms | 6.6 ms |
| prompt build | 1.3 ms | 2.0 ms | n/a |

**Reading:** our code is not where latency lives. The budget is entirely STT + model + TTS + end-of-turn wait.

## Targets (stated before measuring, so they can be missed)

p50 ≤ 1.2 s and p90 ≤ 2.0 s for turns without a tool call. EMI turns run the tool loop (one extra model round
trip) and are reported separately; a filler line ("ek second, hisaab lagati hoon") is spoken if the model is
slower than 1.5 s so the caller never sits in silence.

Design choices made *for* latency: persona + KB are one cached prefix (identical for every user and both
channels, so the cache is shared); voice replies are capped at 2 sentences; sentences stream to TTS as soon as
the guard passes each one (no waiting for the whole reply); effort is set explicitly to `low` for the call path
(Haiku 5.5 defaults to `medium`); thinking is adaptive, with `SARA_THINKING=disabled` available as a measured option.

## How to produce the real numbers (≈10 minutes)

```bash
cp .env.example .env     # set SARVAM_API_KEY, and ANTHROPIC_API_KEY or `ant auth login`
uv run sara doctor --live          # proves the Anthropic call AND the Sarvam key, credits, websocket TLS
uv run python scripts/voice_loopback.py --script emi     # synthetic caller through the real pipeline (a few ₹)
uv run sara             # open the page, press Call, say ~20 things (the 12 scripts in docs/test-calls.md)
uv run sara latency-report
```

The report prints p50 / p90 / max per stage, split into tool and no-tool turns, plus two sections that did not exist
before: **[barge-in]** (caller starts talking → interruption fires, interruption → Sara's audio stops, automatic, on
its own trace rows so it never counts as a turn) and **[model reliability]** (turns with a handled model fault, how many
still got an answer, how many ended on a recovery line). Barge-in timing is unit-tested but has **not yet been observed on
real audio**.

## Known caveats of the method

- Server-side marks only: browser capture, network and playout (typically 50-150 ms) are not included.
- One synthetic voice, n=3 per configuration, offline model: see above.
- The TTS first-audio outlier (1.5 s, seen once) is unexplained; it may be a websocket (re)connect. Watch it in the live runs.
- The Smart Turn and `realtime` options are measured on this one clip only.
- Fallback providers (Deepgram, ElevenLabs) are wired behind `SARA_STT` / `SARA_TTS`, **never exercised**.


## A real call with the male voice (API setting), and a real model stall

One call through headless Chrome with the male setting (voice `shubh`), real Sarvam and `gpt-6-luna`, caller "Sara, meri beti ki shaadi kab hai?": **last sound → first audio 2.59 s**
(end-of-turn 1.00 s, model first sentence 1.40 s, TTS first audio 0.19 s). It is one run and agrees with the table above: the target is still missed by the same three blocks.

**Outage seen on a person's call:** for 2-3 minutes, requests to the model returned nothing within the 4 s call deadline, on both attempts, and Sara repeated one apology each time. A replay of the same
conversation a few minutes later answered in ~1.5 s, so it was the provider, not the prompt. Changes: a *different* backup model for the hedge (`gpt-5.4-mini`; before, the "backup" was the same model),
an apology that differs each time, and the call ends after the third failure in a row. **Measured** by forcing the main model to hang with the real backup behind it: 3 of 3 call turns answered,
first sentence 2.41, 5.39 (EMI with its tool round) and 2.21 s, against ~1.0-1.4 s normally: the 1.5 s hedge wait is the price. The provider's own stall was not reproduced.
