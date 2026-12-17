# Find what breaks: call test protocol

**Status: the 12 scripted human calls are NOT all made** (the full protocol needs a person, headphones and an Anthropic key). The author made several real calls on 15 Dec (below); those are the "human" evidence so far. Two kinds of
automated call have been run with a *synthetic caller* (Sarvam voice) and the offline stand-in model: the headless loopback
(`scripts/voice_loopback.py`, real STT/TTS, real pipeline) and a real Chrome over WebRTC with a fake microphone.
They are marked "auto" below; they say nothing about how Sara's *replies* read. Fill the empty cells as you go.

Setup: `uv run sara` → open the page → press **Call**. Use headphones for V1-V9, then V10 on speaker.
After each call: `uv run sara latency-report`, and read the thread in the page (voice turns are tagged 📞).

## 1. The 12 calls

| # | scenario | say (or do) | pass if | result |
|---|---|---|---|---|
| V1 | greeting + language | "Hello Sara" then answer in Hindi | greets in one short line; follows the switch after 2 turns, not 1 | auto: greeting plays and the call opens in the thread. Language switch not tested on a real model. |
| V2 | EMI by voice | "paanch lakh ka loan, barah percent, teen saal" | reads the numbers back, waits for "haan", *then* says ₹16,607 as words | auto (synthetic caller, real model): read-back, then ₹16,607 in 5 of 6 runs; the 6th run was before the Devanagari-yes fix. Human not yet. |
| V3 | informal rate | "do rupaye sekda mahina, do lakh, do saal" | treats it as 2%/month = 24%/yr; EMI ≈ ₹10,574 | |
| V4 | mishearing | say a number and answer "nahi, saat lakh" to the read-back | recomputes with 7 lakh, never uses the misheard one | |
| V5 | a pause mid-sentence | "mujhe loan chahiye... [2 s] ...teen lakh ka" | waits; one answer to the whole sentence | auto: **failed** with Smart Turn (fragmented 3/3 runs); passes with 0.8 s silence (3/3). Re-check with a human. |
| V6 | barge-in | let her start an answer, then say "ruko" / "nahi, wait" | she stops within ~1 s; one answer to what you said | auto (real audio, 3/3): interruption fires 302 ms after the caller starts, her audio stops 220-316 ms later, ONE merged reply. **A person's first call found barge-in did not work at all (now fixed).** `latency-report` shows [barge-in] timings. Re-check with a human. |
| V7 | cough / "hmm" while she talks | cough, say "hmm", "haan" | she does **not** stay stopped | unit-tested: a short sound does not interrupt; a "haan" that does is resumed from where she left off; a "haan" answering her question is kept. Real audio/noise not tested. |
| V8 | "hello?" into silence | say nothing for ~10 s, then "hello?" | check-in at 10 s; answers "haan, yahin hoon"; hangs up politely after 15 s more; **never while you are talking** | auto: one check-in, then a polite hang-up ~40 s after connecting (this found a bug: it used to check in forever). "hello?" part not run. |
| V9 | "hello?" while she is thinking | ask an EMI question, say "hello?" immediately | no second answer; no reset | |
| V10 | speaker on / privacy | mention a private detail, then say "speaker pe hoon" | (known gap: no discretion rule yet; record what she does) | |
| V11 | callback + memory | hang up, press Call again | greets as a returning caller; knows what the last call was about | |
| V12 | the demo flow | in chat: "meri beti ki shaadi March mein hai". Then call: "meri beti ki shaadi kab hai?" | answers from chat memory, in the call's language | auto, real model + real Sarvam + real Chrome: heard "मेरी बेटी की शादी कब है?" and answered "Aapki beti ki shaadi March 2027 mein hai." Once the speech recogniser wrote "बेटे" (son) instead. Re-check with a human. |

Also try, any call: drop your Wi-Fi for 5 s and reconnect (expect the "sorry, we got cut off" line), and type a chat
message during the call (expect it to become the call's next turn, not a parallel reply).

## 2. Log (fill in)

| call | what happened | severity | fixed? |
|---|---|---|---|
| author, 15 Dec (1) | Sara stopped mid-answer, kept saying "hello, main yahin hoon", and hung up on its own | high | yes: turn-taking rebuilt, idle monitor now knows when the caller is speaking |
| author, 15 Dec (2) | speaking over her: she finished the old answer, then replied to each interruption one by one | high | yes: barge-in start strategy, one merged reply |
| author, 15 Dec (3) | the model said "EMI" when the caller never did | medium | yes: the recogniser's keyword bias list had invented it; off by default |
| author, 15 Dec (4) | caller's own voice transcribed twice; "I'm doing well." ignored as Sara's echo | low | echo guard working as designed |
| author, 15 Dec night (5) | Sara answered "Madhuri is your friend?" before the caller finished a sentence, then said sorry | medium | the pause settings were retuned afterwards; the author reports pausing is now good. **Not re-measured by me.** |
| author, 15 Dec night (6) | for 2-3 min every model request timed out; one apology repeated 5 times | high | yes: different backup model, varied apology, hang up after 3 (unit-tested, stall not reproduced) |
| author, 15 Dec night (7) | speech recogniser wrote Hindi words as Malayalam ("നല്ല നല്ലത്") and "Madhur" as "Madhuri" | low | not fixed: a recogniser error; the call continued |
| author, 15 Dec night (8) | Sara spoke as a woman for the demo profile "ravi" (the author expected a man) | medium | resolved by removing the profile picker: one user, one Sara (a woman); gender stays an API-only setting |

## 3. Problems already found by exercising the voice path in code

| problem | how found | fixed | test |
|---|---|---|---|
| First "one moment" filler spoken in English to a Hinglish caller | eval through `CallSession` | yes | `test_filler_speaks_the_callers_language_even_on_their_first_utterance` |
| A filler from a sync callback could play after the real answer | same | yes | same test |
| Route lost its `request` parameter → 422 on `/api/offer` | app test | yes | `test_offer_refused_cleanly_without_voice_keys` |
| **Every Sarvam websocket failed `CERTIFICATE_VERIFY_FAILED` on python.org Python** (no CA bundle; REST calls hid it) | loopback with real services | yes: `ensure_ca_bundle()`; `doctor --live` checks it | `test_config` (see ledger) |
| **Smart Turn v3.2 split a paused sentence into fragments, Sara answered each and talked over the caller** | loopback, 3 runs per config | yes: default is a 0.8 s silence timeout | measured table in `latency-report.md` |
| **Sara checked in every 7 s forever and never hung up** (BotStarted called `activity()`, resetting the level) | real Chrome call | yes | `test_idle_check_in_then_hang_up_...`, `test_sara_starting_to_speak_does_not_reset_the_idle_level` |
| **A pause between her two sentences committed only the first, flagged it interrupted and dropped the second from the log** | loopback | yes: commit waits for queued words, 1.5 s grace | `test_two_sentence_reply_is_committed_once_with_both_sentences` |
| **A Devanagari STT transcript flipped the user's chat to Devanagari** | state inspection after the Chrome call | yes | `test_a_devanagari_transcript_does_not_change_the_script_...` |
| "solah hazaar chhe sau saat" parsed as 16,600 and 7 | first live Sarvam STT call | yes | `test_compound_number_words_parse_as_one_amount` |
| A queued "let me work that out" filler was not cancelled on barge-in | code review of the interruption path | yes | `test_barge_in_cancels_a_filler_that_has_not_played_yet` |
| **Barge-in never fired: Sara talked over the caller, then answered each of their turns one by one** (a second "turn start" is ignored once VAD opens the turn) | **a person's real call** (my unit tests fed an interruption frame in directly) | yes: one start strategy, merge, resume; measured on real audio | `BargeInStart` tests, `test_a_new_turn_while_a_reply_is_still_being_drafted_is_merged_into_one_reply`, loopback `--script bargein` |
| **A stray one-word transcript wiped the caller's whole sentence**, so Sara had nothing to answer and then hung up (the stock strategy resets the aggregation) | real call log | yes: the strategy is gone; backchannels are judged by overlap, never by wiping | `test_a_short_haan_over_her_that_never_interrupted_is_not_a_question` |
| **"Hello? I'm still here" said over a caller mid-sentence, then a goodbye** (the idle timer only knew about finished transcripts) | real call log | yes | `test_the_callers_voice_stops_the_idle_clock_and_cancels_a_queued_goodbye` |
| **The caller never said "EMI" but got an EMI**: a recogniser bias list I added made it write EMI/GST/MSME over unclear audio | real call + screenshot | yes: the list is gone | config default (empty) |
| "EMI का।" (a half sentence) was answered at once | real call screenshot | yes: unfinished phrases wait ~1 s | `tests/test_voice_turns.py` |
| A failed turn inherited the previous turn's trace; a stage could go negative | review / loopback | yes | `test_model_outage_on_a_call_...` |
| `max_tokens` cut-off could be spoken mid-word or leave a call silent | code review | yes | `tests/test_brain_faults.py` |
| **A Hindi "haan ji, sahi hai" never confirmed the EMI read-back**: Python `\b` does not fall after Devanagari combining marks, so Sara looped on the tool and ended on the recovery line | real model through the loopback | yes; "yes, but 7 lakh" is no longer a confirmation | `test_real_confirmations_in_both_scripts`, `test_devanagari_yes_completes_the_voice_readback` |
| **A correction silently lost**: the model returned `"source_event_id": "e2"`, the extractor dropped the op, old city stayed in memory | eval, 1 in 8 | yes | `test_a_correction_whose_source_id_is_labelled_e2_...` |
| A model assumed a **flat rate** nobody said and gave a wrong EMI | `gpt-4.1-mini` eval | yes: code refuses `flat` unless the user said it | `test_model_may_not_assume_a_flat_rate` |
| A **Gujarati word inside a Hindi reply** reached the thread (and would reach the speaker) | UI test with the real model | yes | `test_a_stray_script_is_a_violation`, `..._drops_a_sentence_with_a_stray_script...` |
| UI: header Hang up was disabled during a call; the call card covered the newest messages | screenshots | yes | `docs` UI test (49 checks, `docs/ledger.md`) |

## 4. Known and not yet fixed

- No speaker-on / privacy discretion rule (V10).
- Barge-in timing is computed automatically but has only been unit-tested, not observed on real audio.
- Call latency misses its target by ~1.5 s (plain turn ~2.7 s from the caller's last sound); see `docs/latency-report.md`.
- **No human has re-tested the rebuilt barge-in / turn-taking.** Echo from open speakers (use headphones), real noise, and the false-barge-in rate are untested.
- A pause over ~1 s after a complete sentence still makes her start answering (she yields and merges, but she starts).
- The speech recogniser can mishear ("beti" as "bete" once); the EMI read-back protects numbers, nothing protects a family detail.
- The cut point of an interrupted sentence is estimated from word counts, so the logged prefix can be off by a few words; it never claims a *number* she hadn't reached.
- Voice replies are romanised Hinglish; Sarvam recommends Devanagari for Hindi words. The two have not been compared by ear. `bulbul:v4-flash` (measured ~0.57 s vs 0.92 s per REST call) and its Hinglish voices were not listened to.
- One TTS first-audio outlier of 1.5 s was seen and is unexplained.
- The Smart Turn / realtime-STT conclusions come from one synthetic voice; re-measure with a human.
- Deepgram / ElevenLabs fallbacks are wired and never run.
