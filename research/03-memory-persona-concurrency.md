# 03 — Memory, one-thread-across-channels, concurrency, language, persona, model choice

Research date: 2026-12-14. Scope: design inputs for "Sara" (BRIEF.md). Legend: **[V]** = checked against a primary source today; **[S]** = secondary source (blog/aggregator/press); **[U]** = unverified / inferred / could not confirm.

---

## TL;DR recommendations

| Area | Recommendation |
|---|---|
| Memory | **Hand-roll it**: SQLite `facts` table with `superseded_by` + hard-delete on "forget", LLM extraction after each committed turn returning structured ops. Don't take mem0/Zep/Letta/LangMem as a dependency for a 12-h build where "forget" must be *guaranteed and testable*. |
| Forget semantics | "Forget X" = hard-delete matching facts **and** redact the source messages/transcripts/summaries that mention X, then assert in a test that X is absent from every prompt-building source. Facts-only deletion is the ChatGPT failure mode. |
| Thread | One append-only `events` table per user (chat msgs, voice utterances, call start/end, call summary, memory ops), `channel` column. Prompt = recent N events from **all** channels + facts + rolling summary. |
| Concurrency | Per-user async lock (actor). Chat: **burst/debounce ~1.2–1.5 s** then process all pending user msgs as one turn; if a new msg arrives mid-generation **before the reply is delivered**, cancel and restart with all pending msgs; once a reply is delivered it's committed. Voice: barge-in cancels; commit only spoken text. |
| Language | Deterministic first: Devanagari ratio → `hi`; Latin + romanized-Hindi wordlist hit-rate → `hinglish` vs `en`. Sticky per-user preference with hysteresis (switch after 2 consecutive turns, or explicit request). Reply in the user's script. LLM only as tiebreaker. |
| Persona | Short system prompt with concrete style rules + 6–10 few-shot exchanges in all 3 languages; hard cap via deterministic post-check (≤3 sentences, script match, banned phrases) with one regenerate. |
| Eval | Deterministic checks (sentence count, script, banned phrases, EMI number exact, forgotten fact absent) + LLM judge with criteria rubric, pairwise with position swap for tuning rounds. |
| Model | Chat & voice: **Claude Haiku 5.5** (`claude-haiku-5-5`, $0.10/$0.50 per MTok) with thinking off / low effort for voice; Sonnet 5.5 as quality fallback for chat. Measure TTFT ourselves — no trustworthy published TTFT for current small models in their non-reasoning mode. Sarvam-105B/30B as the India-native alternative worth one A/B. |

---

## 1. Long-term user memory

### 1.1 Library comparison (as of Dec 2026)

| | Corrections ("wedding is March, not Feb") | Explicit forget | Provenance | Retrieval into prompt | Fit for 12-h build |
|---|---|---|---|---|---|
| **mem0** | Historic pipeline: extract facts → vector-search similar memories → LLM returns ADD/UPDATE/DELETE/NOOP. **But** OSS v3 `add()` is reported to be **single-pass ADD-only**; contradictions accumulate, retrieval ranks on semantic/BM25/entity with no recency term. Issue open Apr–Oct 2026; supersede/bi-temporal PRs closed unmerged. **[V]** github.com/mem0ai/mem0/issues/4956 | `delete(memory_id)`, `delete_all(user_id)`; `history()` keeps ADD/UPDATE/DELETE events in SQLite (so the deleted text survives in history) **[S]** | metadata dict per memory, user/agent/run ids **[S]** | `search(query, user_id)` → top-k text | Risky: correction behaviour changed under us; you'd end up writing supersede logic anyway. |
| **Zep / Graphiti** | Best-in-class model: bi-temporal edges (`valid_at`/`invalid_at` event time, `created_at`/`expired_at` system time); LLM detects contradiction and sets old edge `invalid_at` = new edge `valid_at`. Old facts invalidated, **not deleted** **[S]** mintlify.com/getzep/graphiti/concepts/temporal-model, blog.getzep.com/beyond-static-knowledge-graphs | Delete episode (cascades only data *only* that episode contributed), delete edge by UUID, delete user (threads+messages+graph). Deletes are **async**; edges deleted leave orphan nodes; invalidated facts stay invalidated. **[V]** help.getzep.com/deleting-data-from-the-graph, help.getzep.com/users | Episode → derived edges (good lineage) | Graph search (semantic+BM25+graph), point-in-time queries | Heavy (graph DB / hosted service, async deletes make "forget then immediately ask" tests flaky). Great *design reference*, poor dependency. |
| **Letta** (ex-MemGPT) | Agent self-edits "core memory blocks" via tools (replace text); archival memory = passages | Delete passage endpoint exists (marked deprecated in one SDK ref); archival is *agent-immutable by default* **[V]** docs.letta.com/api/resources/agents/subresources/passages/methods/delete, docs-v1.letta.com/guides/agents/archival-best-practices | Weak | Core blocks always in context; archival via tool search | Owns the whole agent loop/server — conflicts with our own voice pipeline & latency control. |
| **LangMem** | `create_memory_manager(..., enable_deletes=...)` returns updated docs / `RemoveDoc`; you pass `existing` memories in. Docs disagree on default of `enable_deletes` **[V]** langchain-ai.github.io/langmem/reference/memory | `RemoveDoc` or manage-memory tool delete by id | Up to you (LangGraph store) | LangGraph store search | Closest to hand-rolled; pulls in LangGraph store. Fine, but adds little over 60 lines of our own. |
| **Hand-rolled SQLite** | LLM extraction emits `{op: add|update|forget, key, value, supersedes}`; code applies it transactionally; old row gets `superseded_by` | Hard `DELETE` + redaction of events; synchronous; trivially testable | Every fact row has `source_event_id`, `channel`, `created_at` | Load *all* active facts for user (tens of rows — fits in prompt; no vector search needed at this scale) | **Recommended.** |

Cross-cutting evidence that "forget" is hard: OpenAI's own help docs say deleting a saved memory does **not** remove the info from past chats that "reference chat history" uses; you must delete the memory *and* the chat **[V]** help.openai.com/en/articles/8590148-memory-faq. A 2026 preprint reports a fact told-then-forgotten reappearing next turn because it survives in chat history and dependent assistant replies **[S/U — venue unconfirmed]** arxiv.org/pdf/2609.36414. Lesson: **the conversation log is memory too.**

### 1.2 Recommended design (hand-rolled)

```sql
events(id, user_id, ts, channel TEXT CHECK(channel IN('chat','voice','system')),
       role TEXT, -- user|sara|system
       kind TEXT, -- msg|utterance|call_started|call_ended|call_summary|memory_op
       text TEXT, call_id, turn_id, lang, redacted INTEGER DEFAULT 0)
facts(id, user_id, key TEXT, value TEXT, -- key e.g. 'family.daughter.wedding_date'
      status TEXT CHECK(status IN('active','superseded')),
      superseded_by INTEGER, source_event_id, channel, created_at, updated_at)
forget_log(id, user_id, ts, request_event_id, description, deleted_fact_ids, redacted_event_ids) -- no content copied
user_state(user_id, lang_pref, lang_streak, rolling_summary, summary_upto_event_id)
```

Turn pipeline:
1. Reply generation uses: `facts WHERE status='active'` (all of them) + `rolling_summary` + last ~20 non-redacted events across both channels.
2. **After** the reply is committed (not on cancelled generations), run extraction (cheap model, structured output) over the new user event(s) + current active facts → ops list. Code validates ops (key exists for update; never trust the model with SQL).
3. **Correction**: `update` → insert new row, set old `status='superseded', superseded_by=new.id`. Keep superseded rows (audit, "you said Feb earlier") but never put them in the prompt. Test: after "actually March not Feb", prompt contains "March", not "Feb".
4. **Forget** must be detected **synchronously in the hot path** (before reply), not by the async extractor — the reply itself should confirm ("Done, bhool gayi"). Flow: classify forget intent (regex for `forget|bhool ja|mat yaad rakh|delete` + LLM confirm) → resolve target to fact ids + event ids (keyword/embedding match, LLM picks) → in one transaction: `DELETE FROM facts`, set `events.text='[removed at user request]', redacted=1` for matching events (including Sara's replies that echoed it), invalidate `rolling_summary` and regenerate it from non-redacted events, write `forget_log` without content. Also never re-extract from redacted events.
5. Privacy line for the design note: "forget" = hard delete from DB + prompt; no backups/log retention claims beyond that (be honest that app logs / LLM provider retention are outside scope).

Deterministic tests (the evaluator explicitly wants "how do you know"):
- `test_correction_supersedes`: say Feb → say March → assert active fact = March; prompt string contains no "Feb" for that key.
- `test_forget_removes_everywhere`: tell secret → forget → assert absent from `facts`, from non-redacted `events`, from `rolling_summary`, from the **actual rendered prompt** of the next turn (grep the prompt), and that Sara's next answer to "what did I tell you about X?" doesn't contain it (LLM-graded + substring).
- `test_forget_cross_channel`: say it on voice, forget in chat → gone from both.
- `test_provenance`: fact row's `channel`/`source_event_id` match.

---

## 2. One thread across channels + concurrency

### 2.1 Unified timeline
- Single append-only `events` log per user is the standard event-sourcing answer; channels are just a column. Voice utterances are written as **final** STT segments (not partials) and Sara's voice turns as **only what was actually played** (Pipecat commits only spoken text to context; OpenAI Realtime/LiveKit users report history containing unspoken text as a bug) **[V]** docs.pipecat.ai/pipecat/fundamentals/interruptions; community.livekit.io/t/chat-context-contains-text-that-wasnt-spoken-due-to-interruption/165; AAIF failure #5 **[V]** aaif.io/blog/where-voice-agents-fail-in-production-part-1-latency-turns-and-interruptions
- **Session vs user state**: user state = facts, lang_pref, rolling summary, open topics (persist forever). Session state = call_id, VAD/turn state, current generation handle, audio buffers (ephemeral, lives in the actor).
- **Voice → chat**: on `call_ended`, write a 1–3 line `call_summary` event (cheap LLM) + run memory extraction over the call's utterances. Chat prompt shows recent voice utterances verbatim (they're in the shared log) and the summary as a marker: "[Call 4 min, 10:32] talked about GST notice, daughter's wedding". UI should render voice turns inline in the chat thread with a 📞 marker (proves "one Sara" in the demo video).
- **Chat → voice**: on `call_started`, voice prompt gets the same facts + last ~10 events from any channel + summary; Sara's greeting can reference the last chat topic ("Haan, GST wala notice — kuch hua?").
- **"Call back later about something else"**: a new call is a new `call_id` but the same thread. Prompt includes "time since last contact" and last topic; instruct Sara to follow the caller's new topic and not force the old one (test: call 2 opens with a different topic; Sara must not steer back).
- **Call + chat simultaneously**: same actor serialises both. Policy (recommend, state it in the design note): while a call is active, incoming chat messages are appended to the log and Sara **acknowledges them on the call** if relevant ("Haan, aapka message dekha") or replies in chat with a single short line; never generate two independent replies in parallel from stale context. Simplest defensible version: chat reply generation is allowed but uses the lock, so it sees the voice turns and vice versa.

### 2.2 Message bursts and mid-reply messages — what real systems do
| System | Policy |
|---|---|
| Vercel-style `chat` SDK (npm `chat`) | strategies `drop` (default), `queue`, `burst` (wait `debounceMs`, process collected msgs together), `debounce` (only the last msg), `concurrent`; default 1500 ms **[V]** unpkg.com/chat@4.29.0/docs/concurrency.mdx |
| LangGraph/LangSmith Agent Server "double texting" | `reject`, `enqueue` (default), `interrupt`, `rollback` (delete first run, rerun with both inputs) **[V]** docs.langchain.com/langsmith/double-texting |
| Open WebUI | queue by default (queued msgs merged into one prompt), optional interrupt mode **[V]** docs.openwebui.com/features/chat-conversations/chat-features/message-queue |
| TanStack AI / Ably AI Transport | queue (default) / drop / interrupt; Ably documents cancel-then-send **[S]** tanstack.com/ai/latest/docs/chat/queueing; ably.com/docs/ai-transport/features/double-texting |
| "Killable LLM responses" write-up | 3 s debounce + Redis cancel tokens checked after each external call; cancelled work discarded; "send then write" once past last checkpoint **[S]** sgnt-ai.pages.dev/p/interruptible-llm-responses |
| Character.ai / Inflection Pi / Sesame (text) | **[U]** no public documentation found. Sesame's research post names interruptions/turn-taking as an *unsolved* challenge **[V]** sesame.com/research |
| Research | Users in overlap-capable chat preferred bot deleting and regenerating after interruption **[S]** arxiv.org/html/2501.18103v1 |

**Recommended Sara policy (chat):** per-user actor with `pending: list[msg]`, `gen: Task|None`.
1. On user msg: append to `events` immediately (never lose input), push to `pending`, (re)start debounce timer **1.2 s** (typing indicator from client can extend it; optional).
2. Timer fires → if `gen` running and not yet delivered → cancel it (discard partial, do *not* write it) → start new generation over all pending msgs as one turn.
3. Reply is streamed but "delivered" = committed atomically at end (show typing dots in UI, then the bubble(s)). Once committed, a new message starts a new turn rather than rewriting history. This is the "rollback-until-delivered, enqueue-after" hybrid.
4. Sara may emit 1–3 short bubbles (texting style) — split on sentence boundary after generation, send with small delays.
5. Idempotency: memory extraction only runs on committed turns; cancelled runs have no side effects (the EMI tool is pure so re-running is fine).

Tests: 3 msgs within 1 s → exactly one Sara reply referencing all three; msg arriving at t=+2 s while generating → first generation cancelled, no orphan Sara message in DB, one reply covering both; msg after delivery → separate reply; stress: 20 random interleavings, invariant "Sara replies never interleave out of order and every user msg is covered by exactly one subsequent reply".

---

## 3. Language handling (en / hi-Deva / hinglish-Latn)

Evidence:
- Off-the-shelf LID is weak on romanized Hindi: a 2023 survey found "none of the LIDs have any support for romanized Indian language text (except cld3 for Latin Hindi)"; IndicLID (AI4Bharat) is ~98% on native script but only ~80% on romanized across 20 languages, and romanized Hindi/Urdu overlap heavily **[V]** arxiv.org/abs/2305.15814; EMNLP 2025 improves romanized F1 74.7→88.2 with synthetic data **[V]** arxiv.org/abs/2504.21540. Lingua lists Hindi but nothing says it handles Latin-script Hindi **[U]** github.com/pemistahl/lingua-py. Sarvam has a language-identification API (adds network latency) **[S]** docs.sarvam.ai/api-reference-docs/text/identify-language.md.
- For our 3-class problem, short messages ("haan", "ok ji", "kal milte") defeat statistical LID anyway → **deterministic heuristic + sticky preference** wins on latency and testability.

Algorithm (per message):
1. `deva = count(U+0900–U+097F letters) / letters`. If `deva ≥ 0.5` → `hi` (Devanagari).
2. Else tokenize Latin words; `h = fraction in romanized-Hindi function-word list` (~300 words: hai, hain, nahi/nahin, kya, kyun, mera/meri/mere, tum, aap, kar, karna, raha/rahi, tha/thi, bhi, toh, ji, yaar, accha/acha, haan, kal, aaj, paisa, dukaan, bahut/bohot, kuch, sab, abhi, kaise, …, plus spelling variants). Exclude ambiguous tokens that are also English ("to", "me", "is", "the" don't count; "main" ambiguous). If `h ≥ 0.2` and ≥2 hits → `hinglish`; else `en`.
3. Messages with < 3 letters-words / emoji / numbers → `unknown` (don't update preference).
4. Sticky preference with hysteresis: `lang_pref` changes only after 2 consecutive confident detections of a new language **or** an explicit request ("Hindi mein baat karo", "reply in English"). One borrowed word ("ok", "loan", "GST", "EMI" — whitelist finance/English loanwords so they never count as English evidence inside Hindi) never flips.
5. Reply language = current message's detected language if confident, else `lang_pref`. Script mirroring: Devanagari in → Devanagari out; Hinglish in → **Roman** Hinglish out (never Devanagari); English in → English (maybe a light "ji" if user's history is Hinglish — optional nudge).
6. Voice: STT output script is decided by the STT engine, not the user; use STT's language tag + the same wordlist on the transcript, and choose the TTS voice/script accordingly (Hindi TTS generally wants Devanagari or a code-mixed-capable voice — coordinate with voice research doc). Speak numbers the Indian way ("dus hazaar", "do lakh") **[U — depends on TTS]**.
7. LLM fallback: only when heuristic says `unknown` and pref empty; or just let the reply model mirror.

Research on mirroring: Bawa et al., CSCW 2020 (n=91 Hindi-English bilinguals): users strongly prefer code-mixing bots; bots that **mirror/nudge** based on the user's own mixing were acceptable to everyone; "always code-mix" is riskier; proficiency predicts preference **[V]** microsoft.com/en-us/research/publication/do-multilingual-users-prefer-chat-bots-that-code-mix-lets-nudge-and-find-out/ . Unpredictable/ungrammatical mixing is disliked (Ahn et al., via citation) **[S]**. Survey of code-switching for LT **[S]** arxiv.org/pdf/2301.01967.

Tests: table-driven unit tests (~40 strings incl. "ok", "EMI kitna hoga?", "मेरा loan", "main kal shop band rakhunga", "Main point is…" (English with "main")), plus conversation tests: Hinglish user says one English sentence → Sara stays Hinglish; user says "please reply in English" → switches immediately and stays.

---

## 4. Persona & style: "friend first, finance second"

Prompt ingredients that work (practice, not a cited study):
- Identity in 3–4 lines (who Sara is, who she talks to — kirana/textile/salon owners in Indore etc.).
- **Concrete style rules**: 1–3 short sentences; one idea per message; ask at most one question; no lists/markdown/headers in chat; no "As an AI", no "I understand your concern", no "Great question"; use the user's name/shop sparingly; reference a remembered fact only when relevant (≤1 per reply).
- **When to raise money**: only if (a) asked, (b) explicit stress cues — payment due, EMI, loan, udhaar, GST notice, "paise nahi", "tension", "neend nahi", supplier pressure, slow sales — or (c) user returns to an unresolved money thread. Otherwise stay on the human topic. Even under stress: acknowledge feeling first (1 sentence), then one concrete next step or question.
- **No CA brush-off**: give the specific answer from the cited source; may add "for filing, your CA can do it" only *after* answering.
- **Few-shot**: 6–10 short exchanges covering en/hi/hinglish, small talk, stress, a correction, a forget, an EMI ask. Few-shots steer tone far more than adjectives.
- Voice variant of the prompt: spoken register, no digits-with-symbols ("₹" → "rupaye"), no parentheses/emoji, shorter (1–2 sentences), fillers allowed sparingly ("haan", "achha"), end with a question only when needed.

Length control: instruct + `max_tokens` cap (~120 chat, ~80 voice) + deterministic post-check; if violated, one regenerate with "shorter" system note, else trim to first 3 sentences (never cut mid-sentence).

Evaluation:
- **Deterministic (run every test conversation)**: sentence count ≤3 (Hindi danda "।" counts as a terminator); script match (Deva vs Latin) to expected; banned-phrase regex (`consult (a|your) CA`, `ask your CA`, `As an AI`, `I'm just an AI`, `I understand your concern`, `कृपया अपने CA`); no markdown/bullets; EMI value equals formula output to the rupee; forgotten string absent; no invented numbers (any number in a money answer must appear in tool output or source snippet).
- **LLM-as-judge**: criteria rubric scored 1–5 each, with written rationale first: *sounds like a friend texting*, *specificity (uses context)*, *appropriate money timing*, *language naturalness for an Indore shop owner*, *no lecture*. Use pairwise A/B (old vs new prompt) for the ≤2 tuning rounds, **swap positions and count only consistent wins** — position bias is real **[V]** arxiv.org/html/2406.07791v5; rubric option order also biases pointwise scoring **[S]** arxiv.org/html/2602.02219; verbosity/style bias **[S]** arxiv.org/pdf/2604.23178. Use a different model family/size as judge than the generator where possible; spot-check 10 judgments by hand and report agreement (honesty points).
- **Published Hinglish conversational evals**: none established. Hinglish-Bench (HF dataset, reference-free, LLM-judge + code-mixing metrics) is unreviewed **[U]** huggingface.co/datasets/saidutta69/hinglish-bench; COMI-LINGUA is task NLP not conversation **[V]** arxiv.org/html/2503.21670v3. → Write our own ~15 scripted conversations (5 per language) and say so.

---

## 5. LLM choice (Dec 2026)

| Model | ID / status | Price in/out per MTok | Latency notes |
|---|---|---|---|
| Claude Haiku 5.5 | `claude-haiku-5-5` (released ~Oct 2026) | $0.10 / $0.50 (≤100K prompt) | Adaptive thinking on by default, default effort `medium`; `thinking: {type:"disabled"}` allowed only at effort ≤ high → for voice use **disabled thinking, low effort** to avoid reasoning delay. AA only publishes the "Max" variant TTFT (175 s, reasoning-inclusive — irrelevant for us). AA notes lower hallucination rate (40%) than Gemini 3.8 Flash/GPT-6 Luna, but an over-refusal issue on some agentic tasks **[V]** artificialanalysis.ai/articles/claude-haiku-5-5; Anthropic model table (claude-api skill, cached 2026-11-03) |
| Claude Sonnet 5.5 | `claude-sonnet-5-5` | $2 / $10 | Thinking off via `{type:"between_tools"}`; use for chat quality tier / judge **[V]** |
| GPT-6 Luna | OpenAI small, launched 2026-09-22 | $0.10 / $0.50 | AA: non-reasoning TTFT **1.36 s**, low 1.81 s, ~127 tok/s **[V]** artificialanalysis.ai/models/releases/gpt-6-luna; openai.com/index/introducing-gpt-6-sol-and-luna |
| Gemini 3.8 Flash | exists per AA comparison **[S]**; Gemini 3.5 Flash on Vercel gateway **[S]** | ? | No TTFT found **[U]**. Google has realtime audio models (3.1 Flash Live, 3.5 Transcribe Live) **[S]** blog.google/…/build-with-gemini-3-1-flash-live |
| Sarvam-105B / 30B | `sarvam-105b` (128K), `sarvam-30b` (64K, one page says deprecated); **`sarvam-m` rejected since June 2026** | ? | OpenAI-compatible `/v1/chat/completions`, streaming; India-trained, strong Indic; 30B (2.4B active) aimed at real-time **[V]** docs.sarvam.ai/changelog/2026/6/5.md, docs.sarvam.ai/api/chat-completion/overview |
| GPT-5 mini / GPT-4.1-mini | deprecated/legacy; GPT-5.4 mini/nano superseded by GPT-6 line **[S]** | — | Don't pick |

Recommendation: **Haiku 5.5 for both channels** (one model = one personality, same prompt cache, one vendor), thinking disabled + effort `low` for voice, maybe `medium` for chat money answers; EMI via a deterministic tool, never model arithmetic. Budget for voice: LLM TTFT target ≤ 500 ms p50 inside an ~800 ms voice-to-voice goal (Soniox frames 800 ms as a working target vs ~200 ms human gap) **[S]** soniox.com/wiki/voice-agent-latency-budget; human gap ~200 ms (Stivers 2009, cited) **[S]**. **Measure TTFT from India region ourselves** (10 runs/model, warm, same prompt) and put the table in the latency report — published TTFTs are for US clients and reasoning-inclusive. If Haiku p50 TTFT from India > 700 ms, try GPT-6 Luna non-reasoning or Sarvam-30B as the voice model while keeping prompts identical. Use prompt caching (static system+few-shot prefix first, volatile facts/history after) to cut TTFT on long prompts.

---

## 6. What breaks (seed list for the test plan)

From AAIF "Where voice agents fail in production" (2026-10-27) **[V]**, Picovoice failure-mode guide **[S]** picovoice.ai/guide/voice-agents/common-failure-modes/, plus memory/chat sources above:

Voice
1. Premature end-of-turn on mid-sentence pauses ("mera loan… [pause] … 5 lakh ka") → semantic/acoustic turn detection or longer pause for incomplete sentences. **Test:** pause 1.2 s mid-sentence.
2. Excessive wait after user finishes (dead air) → instrument endpoint→STT final→LLM first token→TTS first audio→playback start per turn; report p50/p95.
3. False barge-in from backchannels ("haan", "hmm", "achha") or noise → min-words threshold but still honour "ruko"/"stop"/"bas". **Test:** say "haan" while Sara speaks (should continue); say "ruko" (should stop).
4. Unspoken text recorded as said → commit only played words. **Test:** interrupt at 1 s, then ask in chat "what were you saying?" – log must contain only the played part.
5. Echo/self-barge-in (laptop speakers) → browser AEC (`echoCancellation: true`), test with speakers not headphones.
6. Stale response to an abandoned question → cancel LLM+TTS on every barge-in.
7. "Hello?" into silence → idle timer (e.g. 6–8 s) → Sara prompts once, then gentle close; and "hello?" from user while Sara is thinking → respond "haan, sun rahi hoon" fast-path.
8. Silent stall when LLM is slow → filler/ack after ~1 s ("hmm, ek second").
9. Hinglish STT WER 27–70% across models on same audio (vendor claim) **[S]** deepgram.com/learn/hinglish-voice-ai-speech-recognition → test numbers/amounts ("pachas hazaar", "2.5 lakh", "dedh lakh") and finance words (GST, EMI, CIBIL) per language.
10. Network jitter mistaken for model latency → log transport stats separately.
11. Cross-call/session mixups → every audio frame bound to call_id; second call while first open.

Chat / memory / persona
12. Double/triple texting → duplicate or out-of-order replies (section 2 tests).
13. Correction not superseding (mem0 v3 ADD-only behaviour is a real-world example) **[V]**.
14. "Forget" leaks via chat history/summary/derived replies (ChatGPT docs + preprint) **[V]/[S]**.
15. Language flip on one English word; Devanagari reply to Roman Hinglish user; switching back to English after a long Hindi session.
16. Persona drift into help-desk (bullets, "Here are 5 tips", disclaimers), over-mentioning memories ("As you told me, your daughter's wedding…" every turn), raising loans when user only chats about cricket.
17. Hallucinated rates/limits/dates; EMI arithmetic errors (must be tool); "ask your CA" brush-off.
18. Companion users are hurt when the bot forgets personal details (Replika 2023 incident) **[S]** incidentdatabase.ai/cite/474 → memory recall tests across channels and after a "call back later".
19. Call + chat simultaneously → two replies built on stale context.
20. Over-refusal on benign finance talk (AA flagged Haiku 5.5 over-refusal on agentic tasks) **[S]** → include a few borderline-but-benign prompts (credit report, loan default worry).

---

## Source list
- mem0 v3 ADD-only issue: https://github.com/mem0ai/mem0/issues/4956 ; critique: https://dev.to/mukesh_13/mem0-auto-resolves-memory-conflicts-for-you-until-it-silently-deletes-one-you-still-need-4f4m
- Graphiti temporal model: https://mintlify.com/getzep/graphiti/concepts/temporal-model ; https://blog.getzep.com/beyond-static-knowledge-graphs/
- Zep deletion: https://help.getzep.com/deleting-data-from-the-graph ; https://help.getzep.com/users
- Letta passages delete: https://docs.letta.com/api/resources/agents/subresources/passages/methods/delete ; https://docs-v1.letta.com/guides/agents/archival-best-practices
- LangMem: https://langchain-ai.github.io/langmem/reference/memory ; https://langchain-ai.github.io/langmem/guides/extract_semantic_memories
- ChatGPT memory FAQ: https://help.openai.com/en/articles/8590148-memory-faq ; preprint https://arxiv.org/pdf/2609.36414
- Concurrency: https://unpkg.com/chat@4.29.0/docs/concurrency.mdx ; https://docs.langchain.com/langsmith/double-texting ; https://docs.openwebui.com/features/chat-conversations/chat-features/message-queue ; https://ably.com/docs/ai-transport/features/double-texting ; https://tanstack.com/ai/latest/docs/chat/queueing ; https://sgnt-ai.pages.dev/p/interruptible-llm-responses ; https://arxiv.org/html/2501.18103v1
- Voice context truncation: https://docs.pipecat.ai/pipecat/fundamentals/interruptions ; https://community.livekit.io/t/chat-context-contains-text-that-wasnt-spoken-due-to-interruption/165
- Voice failures: https://aaif.io/blog/where-voice-agents-fail-in-production-part-1-latency-turns-and-interruptions ; https://picovoice.ai/guide/voice-agents/common-failure-modes/ ; https://soniox.com/wiki/voice-agent-latency-budget ; https://sesame.com/research ; https://deepgram.com/learn/hinglish-voice-ai-speech-recognition
- Language ID: https://arxiv.org/abs/2305.15814 ; https://arxiv.org/abs/2504.21540 ; https://github.com/pemistahl/lingua-py ; https://docs.sarvam.ai/api-reference-docs/text/identify-language.md
- Code-mixing preference: https://www.microsoft.com/en-us/research/publication/do-multilingual-users-prefer-chat-bots-that-code-mix-lets-nudge-and-find-out/ ; https://arxiv.org/pdf/2301.01967
- Judges: https://arxiv.org/html/2406.07791v5 ; https://arxiv.org/html/2602.02219 ; https://arxiv.org/pdf/2604.23178
- Hinglish evals: https://huggingface.co/datasets/saidutta69/hinglish-bench ; https://arxiv.org/html/2503.21670v3
- Models: https://artificialanalysis.ai/articles/claude-haiku-5-5 ; https://artificialanalysis.ai/models/releases/gpt-6-luna ; https://openai.com/index/introducing-gpt-6-sol-and-luna ; https://docs.sarvam.ai/changelog/2026/6/5.md ; https://docs.sarvam.ai/api/chat-completion/overview ; https://blog.google/innovation-and-ai/technology/developers-tools/build-with-gemini-3-1-flash-live/
- Companion memory incidents: https://incidentdatabase.ai/cite/474
