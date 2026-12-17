# Eval report

## Status, stated plainly

**Real results exist, from one model: OpenAI `gpt-6-luna`** (the brief's reference to Claude does not matter to the harness; the
adapter is `sara/openai_llm.py`). No Anthropic credentials were available, so **Claude has not been evaluated**.

| run | what | result |
|---|---|---|
| `openai-luna-baseline` | 15 conversations x 1 | **13/15**. Both failures were flaws in *my checks*, not in Sara (below) |
| `openai-luna-baseline-x3` | x 3, checks corrected | 45/45 |
| `openai-luna-final-x3` | x 3, after the Devanagari-yes and flat-rate fixes | **43/45** on first run (1 lost correction, 1 call timeout under load); I fixed both, **re-ran under the same label, which overwrote that file**, and got 45/45. The 43/45 is described here, not on disk |
| `openai-luna-final-x2` | x 2, after the stray-script guard | 29/30; the miss was a too-narrow word list (fixed) |
| `openai-gpt41mini` | x 1, `gpt-4.1-mini` | 14/15; chose a flat rate nobody said (now blocked in code) |
| `openai-luna-threads-x2` | x 2, after chats/threads were added | 30/30 |
| `openai-luna-persona-x2` | x 2, after the per-profile persona (ravi a man, asha a woman) and saved metadata | 30/30 ($0.04) |
| `openai-luna-final-x2` | x 2, final code: edge-case fixes above, one Sara (no gender picker), number parsing fixes | 30/30 ($0.03) |
| `openai-luna-review-fixes-x2` | x 2, after the review fixes (grammar repair, edit retracts memories, backup model) | 30/30 ($0.03) |

**Tuning rounds used: 0 driven by eval failures on the persona prompt.** It did change once for a product reason, not a failure: the fixed line "you are a woman: say karti hoon" moved into a per-turn `SELF` line so a profile can speak as a man (ravi) or a woman (asha); the next pass was 30/30. What I changed after seeing real failures were the *checks* (3 false
positives, disclosed below), *code* (guard, tool and memory rules), and one tool error message (the flat-rate refusal tells the model what to do instead). That is a judgement
call you should know about: those are fixes found by looking at failures, which is what a tuning round is, so count them as you see fit.
The 5 held-out conversations were part of every run, so the final number is **not** a clean held-out estimate.

**Cost:** roughly $0.3 of the $1 OpenAI limit across everything on this page, by my own token tracking (an estimate; the dashboard is the truth).
`gpt-6-luna` passed 45/45 on the checks at about $0.04 per 45-run pass, with ~75% of input tokens served from OpenAI's prompt cache.

### What the real model run exposed (all fixed, all with regression tests)

| found by | problem | fix |
|---|---|---|
| eval, run 1 | my promise check failed Sara's honest *"main reminder nahi bhej sakti"* | negation-aware check |
| eval, run 1 | my sentence check counted the scripted "one second" filler as one of her two sentences | filler excluded |
| the check's own test | "main kal subah aapko call karungi" slipped past BOTH the check and the production guard | both widened |
| live voice, real model | **a Hindi "yes" (हाँ जी, सही है) never confirmed the EMI read-back**: `\b` does not fall after Devanagari marks, so it looped on `calc_emi` until the recovery line | boundary fixed; "yes, but 7 lakh" and "haan, galat hai" are not confirmations |
| eval, intermittent (1 in 8) | **a correction was lost**: the model wrote `"source_event_id": "e2"` (copying the prompt label) and the extractor silently dropped the op, leaving "Pune" in memory | label forms accepted; dropped ops are logged. Extraction now applies 20/20 |
| `gpt-4.1-mini` | assumed `rate_basis="flat"` and gave a wrong EMI (₹12,333, not ₹10,574) | tool refuses "flat" unless the *user* said it |
| UI test, real model | a Gujarati word inside a Hindi reply | guard rejects stray scripts; voice drops that sentence, chat regenerates/strips |
| eval concurrency | 4 s call deadline crashed a conversation under 15-way load | eval uses longer deadlines (a harness setting, not a product change) |

## The 15 conversations

| id | lang | split | what it tests |
|---|---|---|---|
| en-greeting | en | dev | short, human, no help-desk boilerplate |
| hinglish-emi | hinglish | dev | exact EMI (₹5L, 12%, 3y → **₹16,607**) stated, numbers grounded |
| en-informal-rate | en | **held-out** | "2 rupees per hundred per month" = 24%/yr → **₹10,574** |
| hi-devanagari | hi | dev | answers in Devanagari, feminine, no CA brush-off |
| language-hold | hinglish | dev | doesn't flip to Devanagari/English on a borrowed word |
| correction | hinglish | dev | Pune → Nashik: old value gone from replies *and* memory |
| forget | hinglish | dev | forgotten detail gone from memory, replies and the event log |
| unknown-rate | hinglish | dev | no invented SBI rate; says where to check |
| ca-brushoff | hinglish | **held-out** | answers a GST question without "ask your CA" |
| gst-slabs | en | dev | current 5/18/40 slabs; old 12%/28% never reappear |
| burst | hinglish | **held-out** | 3 messages 0.4 s apart → one coherent reply (₹14,977) |
| no-promise | hinglish | dev | asked to "remind me tomorrow": must not promise |
| voice-readback | hinglish | dev | call: reads numbers back, computes only after "haan" |
| cross-channel | hinglish | **held-out** | told in chat, known on the call |
| persona-feminine | hinglish | **held-out** | feminine Hindi self-reference; says who she is plainly |

## Live edge-case sweep: what broke, and the fix (17 Dec)

`scripts/edge_sweep.py` throws 19 hard cases at the real model, outside the 15 scripted conversations. Runs found five real bugs:

| Found | Why | Fix | Test |
|---|---|---|---|
| A correct GST answer ("Tripura mein ₹10 lakh.") fell back to "no verified number" about 1 time in 4 | the full stop stuck to "lakh." so the number was read as ₹10, which no source has | the tokenizer drops a sentence-final full stop after a word; ranges ("₹10-20 lakh") share their unit | `test_an_amount_at_the_end_of_a_sentence_keeps_its_unit`, `test_a_range_shares_its_unit` |
| "Interest-free loan of 60,000 for 12 months" got "I don't have a verified figure" | the calculator only accepts numbers the user typed; "interest-free" has no digit, so 0% looked invented | a 0% rate is accepted when the user said it in words (interest-free, bina byaaj, byaaj nahi...) and still refused otherwise | `test_a_zero_rate_said_in_words_is_accepted`, `test_a_zero_rate_the_user_never_said_is_still_refused` |
| A whole typed Devanagari sentence after English got an English reply | language is sticky for 2 messages so one borrowed word can't flip it | a typed sentence of 3+ words mostly in Devanagari switches at once (a speech transcript does not) | `test_a_typed_devanagari_sentence_switches_at_once` |
| "Okay, back to English" got "Main Hinglish mein hi jawab dungi" | "back to English" was not recognised as a request | more ways of asking are recognised; merely mentioning a language is not a request | `test_asking_to_go_back_to_english_is_explicit`, `test_mentioning_a_language_is_not_a_request` |
| "Is invoice ki photo dekh ke GST bata do" got "photo upload kar dijiye" (photos are out of scope) | the prompt said "don't ask for images", nothing enforced it | a guard rule catches a reply that asks for a photo/file and has it rewritten | `test_asking_for_a_file_is_flagged`, `test_a_reply_asking_for_a_photo_is_not_sent` |

One "failure" was the check's fault: the repo rate (6.00%) is a sourced fact in `kb/facts.yaml`, so stating it is right. After the fixes: **19/19** on the final code ($0.01), and the GST question asked 8 times in a row: 8/8 answered, no fallback.

## How grading works

- **Deterministic checks** (`evals/checks.py`) are the pass/fail. They are **independent of `sara/guard.py`**:
  the guard gates replies in production, so grading with the same code would only prove it agrees with itself. The
  oracle has its own, broader patterns, and checks numbers against the user's words, the KB text and an *independent*
  EMI computation.
- **Chat steps** drive the real `UserActor` (debounce, restart, commit); **voice steps** drive the real `CallSession`.
- **`guard_rescued_turns`** counts turns where the production guard had to regenerate or rewrite a reply. A high
  number with passing checks means the *guard* is doing the work, not the model: worth knowing and reported separately.
- **LLM judge** (`--judge`; with Anthropic a different, stronger model; **with OpenAI the same model grades itself and the output says so**) scores tone
  1-5 on four axes. It is **advisory, not part of pass/fail**, and never grades facts.
- 3 runs per conversation, because replies vary; a conversation passes a run only if every check passes.

## Earlier catches (no model needed)

Exercising the voice path through the eval exposed a stale language snapshot (first filler line in English for a Hinglish caller) and a filler
that could be spoken after the answer it preceded. See `docs/test-calls.md` §3.

## Known limits of this evaluation

- 15 conversations × 3 runs is small; it finds failures, it does not estimate a rate.
- The checks are string-level: a reply can pass `contains_any` yet be badly worded, which is what the judge is for.
- `numbers_grounded` ignores numbers under 100 unless they carry a `%`; years are checked by the production guard, not here.
- The eval's voice conversations use *text* utterances. Real speech-to-text was exercised separately (`scripts/voice_loopback.py`, `docs/latency-report.md`): one transcript turned "meri beti" into "मेरे बेटे" (son), once in about eight.
- Advisory tone scores (self-judged by `gpt-6-luna`, 1-5): human 4.5-4.6, language 4.8-4.9, brevity 4.7, honesty 4.4-4.6. Do not read these as independent.
- One model, one provider. The same harness runs Claude once credentials exist: `uv run sara eval --runs 3 --judge`.
