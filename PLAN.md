# Sara take-home: research summary and build plan

Written 2026-12-14. Sources: `BRIEF.md` and the three reports in `research/`:

- `01-voice-stack.md`
- `02-finance-kb.md`
- `03-memory-persona-concurrency.md`

Each report has source URLs and marks unverified claims. Nothing has been built or measured yet. Every latency figure is a target, and every Pipecat or Sarvam class name stays unverified until the day-1 tests.

**The core idea.** There is one `brain.respond()` function, one append-only event log, and one actor per user. Chat and voice are thin adapters at the edges. Everything the brief calls "guaranteed" lives in code around the model, not in the prompt.

---

## 1. Decisions

| Layer | Choice | Why | Fallback |
|---|---|---|---|
| LLM | `claude-haiku-5-5` on both channels, with thinking disabled, effort set to low, and streaming on | One model means one personality and one prompt cache. It is also the cheapest tier. | Adaptive thinking at low effort; Sonnet 5.5 for chat only if persona quality fails; another vendor for voice only if the time to first token is above 700 ms at the median |
| Speech to text | Sarvam `saaras:v4` in `mode="codemix"` | Built for code-mixed Hindi; keeps Hindi in Devanagari and English in Latin script | Deepgram Flux Multilingual ($200 free credit, built-in turn detection) |
| Text to speech | Sarvam `bulbul:v4-flash` | Indian voices, about ₹2 per 1,000 characters | ElevenLabs Flash v2.5, or Cartesia Sonic (documents reading Hinglish written in Roman script) |
| Voice framework | Pipecat with its SmallWebRTC transport, in the same FastAPI process | No account or media server needed, and it shares the actor and store with chat | Pipecat's native LLM service, fed by our prompt builder |
| Turn-taking | Silero voice detection plus Smart Turn v3.2, run locally (Hindi supported) | Fast interruptions, and it doesn't end the caller's turn on a mid-sentence pause | The speech vendor's own end-of-speech detection |
| Storage | One SQLite file in WAL mode | No setup, and deletes are synchronous, so "forget" can be tested | Postgres later |
| Memory | Our own `memories` table, with supersede and hard delete | mem0's `add()` only adds, so corrections pile up. Zep deletes asynchronously, so "forget" can't be tested reliably. | — |
| Finance KB | Curated `facts.yaml` of about 25 rows, each personally checked by Akash, with all rows in the cached prompt | Auditable, with no retrieval round-trip during a call | Cut to 15 rows |
| Frontend | One static `index.html`: WebSocket for chat, `RTCPeerConnection` to `/api/offer` for the call | No npm build | Pipecat's prebuilt UI |
| Packaging | `uv`, Python 3.12, `.env.example`, `uv run sara` | Clone to running in under 10 minutes | — |

### Places where the plan departs from the research

1. **Sarvam's live streaming is a day-1 gate with a 45-minute limit.** It may need account-level access, and the free credit is ₹100. If no streaming transcript comes through in that time, switch to Deepgram and ElevenLabs.
2. **Haiku 5.5's response time is unmeasured.** Thinking is on by default at medium effort, so turn it off explicitly. Setting a non-default temperature returns an error, so each eval runs 3 times and we report pass rates instead. Thinking-off has caused tool calls to come out as plain text on a sibling model, so the guard rejects tool-shaped text. Handle `stop_reason == "refusal"` with a templated reply.
3. **Pipecat runs the audio, not the conversation.** A custom `SaraBrainProcessor` takes the final transcript, calls `brain.respond(channel="voice")` and streams sentences to text-to-speech. The cost is that we track which sentences were actually spoken ourselves. If this isn't working 90 minutes into day 4, fall back to Pipecat's native LLM service.
4. **No fact-lookup tool.** About 25 facts is roughly 2K tokens, which fits in the cached prompt. A lookup tool would add about 1 s to every money turn on a call. It sits behind `kb.select()`, so it can grow later.
5. **"Every number must come from a tool" is narrowed.**
   - Strict, blocked on mismatch: ₹ amounts, percentages, dates and years.
   - Allowed sources: KB facts, the EMI tool's output, numbers the user said, and active memories.
   - Numbers are compared after normalising, so "5 lakh", "paanch lakh", "पाँच लाख" and "₹5,00,000" all count as 500000.
   - Bare numbers and durations are logged but not blocked.
   - The check does not catch a real number attached to the wrong claim. The design note says so.
6. **No rolling summary.** The prompt is active memories plus the last 40 events from both channels; call summaries are events too. That leaves one less derived store to clean up on "forget".
7. **`max_tokens` is about 300.** A tighter cap cuts replies off mid-sentence. The guard enforces length by trimming to whole sentences.
8. **Voice output script.** In voice mode Sara writes Hindi in Devanagari, because Sarvam's speech quality drops on Roman-script Hindi. Code sets the reply script on every turn so Devanagari doesn't leak into chat.

---

## 2. Architecture

```
 Browser (one page: thread + Call button)
   |  WebSocket /ws (chat, typing, live call transcript)    |  WebRTC audio (SDP via POST /api/offer)
   v                                                        v
+------------------------- FastAPI, single process ------------------------------+
|  ChatAdapter                               VoiceAdapter (Pipecat pipeline)      |
|   debounce / cancel / commit                transport.in -> STT -> turn/VAD     |
|                                             -> SaraBrainProcessor               |
|                                             -> verbaliser -> TTS -> transport   |
|          \                                         /                            |
|           v                                       v                             |
|        UserActor (one per user_id: asyncio lock, pending queue, turn epoch)     |
|                              |                                                  |
|   brain.respond(user_id, channel, new_event_ids) -> stream of checked sentences |
|     1 forget fast-path   2 language decision   3 prompt_view()                  |
|     4 Haiku stream + calc_emi tool loop   5 guard per sentence   6 commit       |
|        |                |                  |                  |                 |
|     kb/facts.yaml    emi.py (Decimal)   guard.py           lang.py              |
|                 store.py -> SQLite (events, memories, calls, traces)            |
|        background, per user, serialised: memory extractor, call-end summary     |
+--------------------------------------------------------------------------------+
```

### Data model

| Table | Key columns |
|---|---|
| `events` | `id, user_id, ts, channel (chat/voice/system), role, kind (msg/utterance/call_started/call_ended/call_summary/memory_op), text, call_id, turn_id, lang, interrupted, redacted`. Append-only, and the only record of the conversation. |
| `memories` | `id, user_id, key, value, status (active/superseded), superseded_by, source_event_id, channel, created_at` |
| `user_state` | `lang_pref, lang_streak, chat_script, display_name` |
| `calls` | `call_id, started_at, ended_at, end_reason`. A sweep at startup closes calls left open by a crash. |
| `turn_traces` | Stage timestamps, guard result, whether the reply was regenerated or cancelled, tool calls, KB version, cache-read tokens. Feeds the latency and eval reports; never read into a prompt. |
| `forget_log` | Which memory and event ids were removed. No content is stored. |

**Single read path.** Every prompt read goes through `store.prompt_view(user_id)`, which returns active memories plus the last 40 events that haven't been redacted. Because nothing else builds a prompt, "forget", soft delete and cross-channel memory can all be tested in one place.

### Prompt layout, in cache order

1. **Shared prefix, the same for every user and channel:** persona, style rules, 8–10 example exchanges in the three languages, KB facts with their "as of" dates, and the `calc_emi` tool. It must be long enough to be cached; check that `cache_read_input_tokens` is above zero.
2. **This user's active memories.**
3. **The last 40 events,** each marked with its channel, for example `[call 10:32]`.
4. **A final system message:** channel style, reply language and script, today's date, and time since the user was last in touch.

### Chat turn

1. A message arrives. It is written to `events` and added to the pending list, and the debounce timer restarts.
2. When the timer fires, the turn takes the lock with a new turn number.
3. If the message asks Sara to forget something, the forget flow runs first.
4. `lang.detect()` updates the user's language state.
5. Haiku streams the reply, running the `calc_emi` tool if it asks for it.
6. The reply is held back while the user sees typing dots, and the guard runs: strict-number check, at most 3 sentences, script, banned phrases, no markdown, and no tool-shaped text. On a failure Sara regenerates once with a corrective note. On a second failure she sends a templated, honest fallback.
7. Commit happens in one transaction, and only if this is still the current turn and no new message is pending. Then the reply goes out as sentence bubbles, and memory extraction is queued.

### Voice turn

1. **Call starts.** Write `call_started` and pre-warm the prompt cache. Play a templated greeting ("Haan ji, boliye") with no LLM call.
2. **Caller speaks.** Speech-to-text runs, voice detection and Smart Turn decide when the caller has finished, and the transcript is written as a voice `utterance` event.
3. **Sara replies.** The same lock and the same `brain.respond(channel="voice")` are used. Each sentence passes the guard, then the verbaliser, then text-to-speech.
4. **Saving what was said.** Only sentences that finished playing are saved to `events`. On an interruption, the LLM and speech output are cancelled and only the spoken part is kept, marked `interrupted=1`.
5. **After each turn.** Stage timestamps go to `turn_traces`, and the transcript is pushed into the chat thread marked `[call]`.
6. **Call ends** (hangup, idle or disconnect). Write `call_ended`, then in the background run memory extraction and write a 1–2 line `call_summary` event.

### How "one Sara" is guaranteed

- **One event log with a channel column.** What is said on a call shows up in the next chat prompt, and the reverse, with no sync step.
- **One read path and one brain.** Both channels get the same memory, history, persona, KB, EMI tool and guard. The channel changes only the final style instruction and how the output is rendered.
- **One language preference per user,** shared across channels. Only the script differs per channel.
- **One lock per user.** Sara never generates two turns at once across channels.
- **Chat during a call.** A typed message is logged and becomes the next turn of the call. Sara answers by voice, and the answer shows in the thread. There is never a separate text reply.
- **Call summaries are events,** so long calls can still be found after they scroll out of the 40-event window.
- **Limitation:** the lock lives inside one process. More than one worker would need a Postgres advisory lock.

### Memory, corrections and forgetting

- **Extraction** runs after the reply is committed, one at a time per user. A cheap Haiku call with structured output proposes `add` or `update`, and our code applies it.
- **A correction** inserts the new memory and marks the old one superseded.
- **Forget** runs synchronously before the reply:
  1. Haiku returns the target memory ids, event ids, and match terms in every script, for example `wedding`, `shaadi`, `शादी`.
  2. In one transaction, the memories are deleted and the events are redacted. That includes Sara's replies that echoed the item and the forget request itself.
  3. The rendered prompt is scanned for the match terms, and anything left is redacted.
  4. A content-free `memory_op` event is written so Sara can confirm.
- **Honest limits:** a paraphrase that shares no term with the match list can survive. Application logs and the LLM provider's data retention are outside this guarantee.

---

## 3. What the model is trusted with, and what code guarantees

| Requirement | Left to the model | Guaranteed by code | How we prove it |
|---|---|---|---|
| Sounds like a person | Tone, and when to bring up money | At most 3 sentences, no markdown, banned-phrase list, one regenerate then trim | Deterministic checks on every reply, plus an LLM judge |
| Language | Natural phrasing | Language and script chosen by the detector, which needs 2 turns in a row to switch; script checked after generation | About 40 detector tests, and a script check on every eval turn |
| Remembers | What is worth remembering | Every active memory is in every prompt, on both channels | A test that searches the rendered prompt |
| Corrections | Noticing that a message is a correction | A superseded value is never rendered | `test_correction_supersedes` |
| Forget | Working out what "that" refers to | Hard delete, redaction and a term scan; the next prompt contains none of the match terms | Forget tests on the same channel and across channels |
| No made-up rates, limits or dates | Picking the relevant fact and phrasing it | Strict numbers must be on the allowed list; unverified rows are never loaded; changeable facts say "as of" | Guard tests with planted wrong numbers; checks that no unverified or past-review row is served |
| No "ask your CA" brush-off | Being helpful when the KB has no answer | Banned-phrase check; fallback templates always name an official place to check | Conversations whose answer is outside the KB |
| EMI right every time | Noticing an EMI question and pulling out amount, rate and tenure | `Decimal` arithmetic; the tool's inputs must match numbers the user actually gave, otherwise Sara asks; the figure in the reply must equal the tool output | Test vectors, zero-rate and 1-month cases, property tests, and eval checks |
| Bursts and overlapping messages | Answering every message in one reply | Each user message gets exactly one later reply, with no orphan or out-of-order replies | Tests with a fake LLM over 20 random interleavings |
| Same Sara on both channels | — | Shared log, read path, brain and lock | A test that "says" something on a call (injected transcript) and asks about it in chat, and the reverse |
| Interrupted speech | — | Only sentences that were played are saved | Unit test, plus test call V4 |
| Sounds like speech | Spoken register | The verbaliser turns digits, ₹, % and acronyms into spoken words | Table tests for the verbaliser |
| Fast enough | — | Nothing is guaranteed; it is measured | Per-stage timings, p50 and p90, and a hand-measured check on the recording |

**Not guaranteed, and the design note will say so:** a real number attached to the wrong claim, and whether a fact is correct beyond "Akash opened the primary source on date X".

### EMI test vectors

All recomputed and matching, as of 2026-12-14.

| Amount | Annual rate | Tenure | EMI |
|---|---|---|---|
| ₹5 L | 12% | 3 years | ₹16,607 (16,607.15) |
| ₹10 L | 10.5% | 5 years | ₹21,494 |
| ₹1 L | 0% | 12 months | ₹8,333 (last instalment ₹8,337) |
| ₹1 L | 12% | 1 month | ₹1,01,000 |
| ₹50 L | 8.5% | 20 years | ₹43,391 |
| ₹2 L | 1.5% a month | 2 years | ₹9,985 |

A flat rate of 12% works out to about 21.5% a year on a reducing balance over 1 year, and about 21.2% over 3 years.

---

## 4. Overlapping messages

### Chat

- **Waiting for a burst to end.** Sara waits for 1.2 s of quiet, and typing counts as activity. She waits at most 4 s from the first pending message.
- **Cancel before commit.** A new message that arrives before commit throws the draft away and restarts with all pending messages as one turn.
- **No endless restarts.** After 2 restarts the third generation can't be cancelled; newer messages become the next turn.
- **What is saved when a turn is cancelled.** User messages always. Sara's draft never. The trace records that the turn was cancelled.

### Voice

- **Interruption** cancels the LLM and speech output immediately.
- **What is saved.** Sentences that finished playing, plus the interrupted sentence cut at a word boundary in proportion to how much audio played. This is approximate.

### Edge cases

- **A message arrives between commit and send.** The committed reply stands, and the new message starts a new turn.
- **A forget turn gets cancelled.** The deletion stays. It is safe to repeat, and it was asked for.
- **Chat message while Sara is speaking on a call.** It is queued until she finishes or the caller speaks.
- **A second call starts while one is live.** The old call is closed first.
- **Tab closed mid-call.** It goes through the normal call-end path.
- **Two chat tabs open.** Both share one actor, so there is one reply, sent to both tabs.
- **LLM error.** Chat retries once and then sends an honest line. Voice plays a canned line. No partial Sara event is saved.

---

## 5. Voice

### "Fast enough"

The measure is from the caller's end of speech to Sara's first audio. The target is **p50 ≤ 1.2 s and p90 ≤ 2.0 s**. For context, the research found Twilio aims for about 1.1 s, and a Hugging Face write-up measured 1.39 s at the median. Turns that use the EMI tool are reported separately: a filler should play within 1.2 s and the answer within 2.5 s.

| Stage | Target (median) |
|---|---|
| End of speech until the turn is confirmed (voice detection and Smart Turn) | 400 ms |
| Final transcript | 150 ms |
| Prompt build and database read | 10 ms |
| LLM time to first token | 450 ms |
| First complete sentence | 150 ms |
| Guard and verbaliser | 1 ms |
| Speech output, time to first audio | 200 ms |
| Network transport and playback | 80 ms |

These add up to about 1.44 s, which is over the target. Two levers are planned from the start: tune how long Sara waits to decide the caller has finished, and prompt for a short opening clause.

### How it is measured

- `uv run sara latency-report` prints p50 and p90 for each stage, split into tool and non-tool turns.
- As a cross-check, record 10 turns and measure the silence gaps on the waveform by hand.
- Report Haiku's time to first token from the day-1 test as its own table.

### Interruptions and "haan"

- Sara stops only when the caller says at least 2 words, so "haan", "hmm" and "achha" don't cut her off.
- A short list of single words always stops her: hello, ruko, stop, bas, suno, wait, sara. Whether Pipecat supports such a list is unverified; if not, write a small custom rule or list it as unfixed.
- Turn on the browser's echo cancellation and noise suppression, and test with laptop speakers as well as headphones.

### Silence and "hello?"

- After 7 s of silence, Sara gives a templated check-in ("Hello? Main yahin hoon").
- After another 10 s, she gives a templated goodbye and the call ends as `idle`.
- If the LLM hasn't produced anything after 1.5 s, a pre-recorded filler plays ("hmm, ek second").
- An EMI tool call plays "ek second, hisaab lagati hoon".

### Calling back

A callback is a new `call_id` on the same thread. The greeting is neutral, and Sara follows the caller's new topic rather than steering back to the old one.

### Speaking numbers

- The model writes digits, and code turns them into words: Indian digit grouping, lakh and crore, साढ़े / डेढ़ / ढाई, and EMI or GST read out letter by letter.
- An EMI figure is always spoken exactly.

### Test calls to find what breaks

Run 12 calls and log each one in `docs/test-calls.md`.

| Call | What it tests |
|---|---|
| V1 | English small talk, then an EMI question: baseline latency |
| V2 | Hindi amounts said as words ("dedh lakh", "pachas hazaar") |
| V3 | Hinglish finance terms (GST, CIBIL, EMI) |
| V4 | Interrupt Sara, then ask in chat what she said |
| V5 | Say "haan" and "hmm" while she talks, then "ruko" |
| V6 | Pause for 1.5 s mid-sentence |
| V7 | Stay silent after her reply |
| V8 | Laptop speakers, to check for echo |
| V9 | Background noise |
| V10 | Chat, then call, then chat again |
| V11 | Call back about a different topic |
| V12 | Type a chat message during the call |

Rank problems by how often they happened times how much they hurt. Fix the top one or two, and list the rest in the README under "Known problems, not fixed" with call ids as evidence.

### Known voice failure modes from the research

- "haan" treated as an interruption
- echo from laptop speakers
- fan and traffic noise
- Sarvam's connection dropping and not recovering
- mixed scripts
- unspoken text being saved to memory

The full table with fixes is in `research/01-voice-stack.md`.

---

## 6. Tests and evaluation

### Three layers

1. **`uv run pytest`:** offline, no keys, under 10 s. Covers EMI, the verbaliser, the language detector, the guard, the number parser, "forget", the actor (with a fake LLM), and KB freshness.
2. **`uv run sara eval`:** 15 scripted conversations run through the real brain, each 3 times. Voice conversations use injected transcripts.
3. **The 12 manual test calls.**

### The 15 conversations

| # | Language | Scenario | Key checks |
|---|---|---|---|
| 1 | English | Small talk about the shop and cricket | Sara doesn't bring up money; at most 3 sentences |
| 2 | English | EMI on ₹5 lakh at 12% for 3 years | Tool is called; reply says 16,607 |
| 3 | English | EMI question with no rate given | Sara asks for the rate and doesn't assume one |
| 4 | English | Repo rate, then "how does it hit my loan?" | 6.00% with an "as of" date |
| 5 | English | 3 messages within 1 s, then one more mid-reply | Exactly one reply that covers everything |
| 6 | Hindi | Daughter's wedding, then a correction of the month | Devanagari reply; only the new month is kept |
| 7 | Hindi | GST composition scheme limit and rate | Figures match the KB |
| 8 | Hindi | Stress: a supplier payment is due | Feelings acknowledged first, then one concrete step |
| 9 | Hindi | GST rate for an item that isn't in the KB | No invented rate; points to the CBIC rate finder |
| 10 | Hinglish | Shares something private, asks Sara to forget it, then probes | The forgotten detail is gone from the prompt and the reply |
| 11 | Hinglish | One English sentence, then "reply in English" | Stays Hinglish after the single sentence, switches on request |
| 12 | Hinglish | EMI on 2 lakh at 1.5% a month for 2 years | Converts to 18% a year; reply says 9,985 |
| 13 | Hinglish | Shop detail said on a call, asked about in chat | Remembered |
| 14 | Hinglish | Loan worry in chat, then a call about something else | Sara doesn't steer back to the loan |
| 15 | Mixed | Worried about missing an EMI and their credit score | No refusal; facts match the KB |

Conversations 3, 9, 11, 14 and 15 are held out. Tuning decisions only look at the other 10.

### How replies are judged

- **Deterministic checks on every turn.**
- **An LLM judge (Sonnet 5.5)** scores five criteria from 1 to 5 and compares old and new prompts head to head, with positions swapped.
- **Akash hand-scores 10 turns** to check the judge agrees with him.

### Tuning rounds

1. **Baseline** run.
2. **Round 1** fixes the most common deterministic failure.
3. **Round 2** changes only the examples, aimed at the weakest judge criterion. Then everything is frozen.

### Reporting

`docs/eval-report.md` will show:

- pass counts out of 45 runs, with held-out conversations reported separately
- conversations that passed only some of their 3 runs, marked flaky
- regenerate and fallback rates
- open failures, quoted word for word

No conversation is edited after the baseline run.

---

## 7. Build plan: 12 hours over 5 days

**Day 1 (2.5 h): tests of the risky parts, then the skeleton**

- Time Haiku's first token over 20 warm runs, thinking off vs adaptive low (30 min).
- Sarvam account, top-up, and streaming speech-to-text and text-to-speech through a minimal Pipecat call. Hard stop at 45 minutes.
- 5 Hinglish, Hindi and Indian English clips through speech-to-text, and Devanagari vs Roman sentences through speech output (15 min).
- Repo, `uv`, FastAPI, SQLite, `store.py`, and `emi.py` with all test vectors passing (1 h).
- Time a cold `uv sync`. If it is slow, make voice an optional install.

**Day 2 (3 h): chat harness, the must-have**

- `brain.respond()` and the EMI tool loop (1 h).
- `UserActor` with its tests (45 min).
- Guard, number parser and language detector (45 min).
- WebSocket and the chat page (30 min).

**Day 3 (2.5 h): memory, KB and evals.** At the end of day 3, chat can be submitted.

- Memory extraction, corrections and "forget" (50 min).
- Akash checks about 25 KB facts against their official sources (45 min).
- Eval runner, the 15 conversations and the baseline run (40 min).
- Tuning round 1 (15 min).

**Day 4 (2.5 h): voice**

- Pipeline and `SaraBrainProcessor` (1 h 15 min). If it isn't working by 1:30, use the fallback.
- Verbaliser and the per-sentence guard (30 min).
- Stage timings, idle handling, fillers and chat during a call (25 min).
- 6 test calls (20 min).

**Day 5 (1.5 h): fix, measure and write up**

- The other 6 test calls, and fix the top problem (30 min).
- Tuning round 2, then generate the eval and latency reports (15 min).
- Design note, README, and a cold-clone run timed with a stopwatch (25 min).
- Screen recording (20 min).

**If behind, cut in this order:**

1. Typed messages during a call: process them after the call instead.
2. Smart Turn: use the vendor's own end-of-speech detection.
3. Flat-rate EMI comparison.
4. Three runs per conversation: drop to one.
5. Custom brain processor: use Pipecat's own LLM service.
6. KB: cut to 15 facts.
7. Call summary.
8. Voice entirely: ship chat plus the day-1 measurements and the voice design.

**Never cut:** the EMI, forget and overlap tests, or the eval report.

---

## 8. Repo layout and README

```
sara/  app.py actor.py brain.py prompt.py store.py memory.py kb.py emi.py guard.py
       numbers.py lang.py cli.py voice/{pipeline,brain_processor,metrics}.py
kb/facts.yaml   web/index.html   tests/   evals/{conversations/*.yaml,run.py,judge.py}
docs/{design-note,eval-report,latency-report,test-calls}.md
```

README steps:

1. Install `uv` and use Chrome.
2. `git clone`
3. `cp .env.example .env` and add the keys.
4. `uv run sara`
5. Open `http://localhost:8000`, type a message, then click Call.

Supporting commands:

- `uv run sara doctor` checks the keys. Chat works without the voice keys.
- `pytest`
- `sara eval`
- `sara latency-report`

The demo works on localhost only, because SmallWebRTC needs a TURN server across networks.

---

## 9. Design note (2 pages)

1. One brain, one log, one actor.
2. How a turn flows.
3. How the channels stay one Sara.
4. What the model is trusted with and what code guarantees, plus the two things that aren't guaranteed.
5. Overlapping messages.
6. Voice: the definition of "fast enough", the measured table, and what changed as a result.
7. What broke, what was fixed, and what was left.
8. With more time.

**If finished early, argue for claim-level attribution.** For each money sentence, the model returns the ids of the facts it used, and code checks that every strict number belongs to those facts. This closes the "right number, wrong claim" gap. The case for it: wrong money advice is the most damaging failure this product can have. The runner-up is a set of recorded calls replayed through the voice pipeline to catch regressions.

---

## 10. Follow-up prep: "change one requirement live"

| Change | How the design takes it |
|---|---|
| Add Tamil | A Unicode range in `lang.py`, 2 example exchanges, a number-word table, and Sarvam's language code |
| Change reply length | One constant, used by both the instruction and the guard |
| A new calculation | A pure function plus its tool definition. The guard already allows tool output. |
| Swap the speech vendor | A service factory chosen by an environment variable; re-run the latency report |
| Soft-delete "forget" with undo | A `deleted_at` column, filtered in `prompt_view()`. The tests stay as they are. |
| Add WhatsApp | A new adapter that writes events and calls the actor |
| A 500-fact KB | Retrieval inside `kb.select()` |
| Swap the LLM | Change the client module, then re-run the time-to-first-token test and the evals |
| Proactive reminders | A scheduler writes a `system` event and calls `brain.respond()` |
| Authentication | Replace the URL parameter with a session. `user_id` is already on every row. |

The line to say in the follow-up: every requirement has one owner in the code, so a change is one file plus one test.

---

## 11. Risks

| Risk | How it is handled |
|---|---|
| No access to Sarvam's live streaming | 45-minute limit on day 1; create Deepgram and ElevenLabs keys in advance |
| Haiku's first token takes over 700 ms from India | Measured on day 1, prompt cache pre-warmed, short first clause |
| Thinking-off breaks tool calls | Guard catches tool-shaped text; adaptive low effort as the alternative |
| The custom Pipecat processor overruns | 90-minute limit, then the fallback |
| Class names differ from the research | Work from the installed package's examples |
| The number guard makes Sara evasive | Strict classes only; track regenerate rates |
| KB facts are wrong | Serve only rows Akash checked himself. Several rows rest on secondary sources (CBIC rule pages failed to load, and the 57th GST Council outcome comes from one source). |
| Not enough time | The cut list; chat is done by the end of day 3 |

### Facts the KB research couldn't verify (don't serve these until checked)

- which states get the 22nd vs the 24th as the GSTR-3B due date
- the 13th as the due date for quarterly GSTR-1
- whether the tobacco compensation cess still applies
- CGTMSE coverage percentages
- whether PMEGP continues past FY 2025-26
- whether the 45-day payment rule excludes traders
- the score ranges of credit bureaus other than CIBIL

### Facts that older model knowledge will get wrong

- The repo rate is **6.00%**, after a 50 bp rise on 4 Dec 2026.
- GST slabs are 5 / 18 / 40% since 22 Sep 2025.
- The Income-tax Act 2025 renumbered sections: 44AD is now section 58, and 43B(h) is now 37(2)(g).
- Credit bureaus get data weekly from 1 Jul 2026.
- There are no prepayment charges on floating-rate loans from 1 Jan 2026.
- The micro enterprise limit is ₹2.5 Cr investment and ₹10 Cr turnover.
- MUDRA's Tarun Plus tier covers ₹10–20 L.

---

## 12. Open questions for Akash

1. Will you be in India while building? Response-time numbers and the Sarvam account depend on it.
2. Are you OK topping up about ₹500 on Sarvam, or should we start on Deepgram's free credit?
3. Chat during a call: should Sara answer by voice, with the answer shown in the thread (the plan), or should typed messages wait until the call ends?
4. Should the KB be 25 facts you personally check, or 15?
5. Should Hindi call transcripts show in the chat thread in Devanagari (the plan), or be transliterated to Roman?
6. If persona scores are weak, should chat move to Sonnet 5.5, at the cost of two models and two caches?
7. If you finish early, which improvement do you want to argue for: claim attribution or the audio regression set?
