# Sara: one companion, two front doors

Sara is a chat + voice companion for small-business owners in India (English, Hindi, Hinglish).
**One backend, two doors.** Text chat and a browser call are thin adapters over the same `brain.run_turn()`,
the same append-only event log and the same per-user actor, so Sara is one person on both channels:
same memory, same language, same thread.

> **Read this first: what has and has not been run.** 573 tests pass (no network, no keys). With an OpenAI key the whole system has been
> run for real: the 15 conversations against `gpt-6-luna` (30/30 runs on the latest pass), a 19-case live edge sweep (`scripts/edge_sweep.py`, which found five bugs, all fixed), the voice
> stack against real Sarvam speech-to-text and text-to-speech (headless, and in Chrome over WebRTC with a synthetic caller), the UI (80 browser
> checks, including the demo flow: a fact told in chat is recalled on a call), and **real calls by the author**, which found the worst bugs (barge-in
> never fired, a looping "hello, main yahin hoon", a recogniser bias list that invented "EMI", one repeated apology during a 2-3 minute model stall); all are fixed
> and in `docs/test-calls.md`. After the rebuild the author reports pausing and interruption now behave. **Not run: Claude** (no credentials), the full
> 12-call human protocol, and echo on open speakers. **Call latency misses its target by a lot** (a plain turn takes ~2.7 s from the caller's last sound,
> against 1.2 s), see `docs/latency-report.md`.

## Run it (clone → talking in under 10 minutes)

Needs Python 3.11+ and [`uv`](https://docs.astral.sh/uv/).

```bash
git clone <this repo> sara && cd sara
uv sync --extra dev --extra voice        # ~35 s
uv run sara doctor                       # tells you exactly what is and isn't configured
uv run sara                              # http://127.0.0.1:8000
```

**With no keys at all** it starts in a clearly-labelled *offline demo mode* (rule-based replies) so you can
click through the UI, the memory panel and the real EMI tool. It is not Sara's real voice.

**For the real thing** add credentials in `.env` (`cp .env.example .env`), any one of:

```bash
OPENAI_API_KEY=...        # default model gpt-6-luna; SARA_OPENAI_MODEL to change; SARA_OPENAI_BUDGET_USD is a hard spend stop
ANTHROPIC_API_KEY=...     # or `ant auth login`; Claude Haiku 5.5. Anthropic wins if both are set; force one with SARA_LLM=openai|anthropic
```

**For the call button** also set `SARVAM_API_KEY` in `.env` (speech-to-text and text-to-speech). `uv run sara doctor --live`
then proves the key, the credits and the websocket path, and says which one is wrong. Chat never depends on voice.

| command | what it does |
|---|---|
| `uv run sara` | web app: chat, live call panel, "what Sara knows" panel with forget, dark mode, phone layout |
| `uv run sara chat` | the same Sara in the terminal |
| `uv run sara doctor [--live]` | config check, KB freshness, one optional real call |
| `uv run pytest` | 573 tests, ~35 s, no network, no keys |
| `uv run sara eval --validate` | check the 15 test conversations |
| `uv run sara eval --runs 3 --judge` | run them against the real model (needs a key; ~$0.04 on gpt-6-luna) |
| `uv run sara latency-report` | stage-by-stage latency of recorded calls, barge-in timings, model-fault recovery |
| `uv run python scripts/voice_loopback.py` | a synthetic caller talks to the real pipeline through real Sarvam STT/TTS, no browser (costs a few ₹) |

## What it does not do (on purpose)

- **No authentication** (the brief puts it out of scope). `user_id` is a plain parameter: anyone who can reach the server can read or change any profile,
  including `PUT /api/profile`. Thread ids separate conversations (another profile gets a 403 on someone else's chat), but that is not access control.
  Run it on localhost only.
- **No CI for anything that needs keys.** `.github/workflows/tests.yml` runs the tests and the conversation-file check on every push; the browser check and
  the real-model eval are run by hand.

## Threads, message ids, and how context is assembled

- **thread** = one conversation, id `th_<10 hex>`. **message** = `<thread_id>:<seq>` (`th_ab12cd34ef:7`), numbered 1, 2, 3 within the thread, never reused, stable across restarts. Chat messages **and calls** made in a thread share its history.
- **A turn's context** = *that thread's* history up to the message that triggered the turn, plus the user's memories (**none** if the thread was started with memory off), plus the per-turn note. Nothing from another thread can reach the prompt. See it with `GET /api/threads/{id}/context?upto=<message_id>`: it uses the same read path as a real turn.
- **Fresh chat:** `POST /api/threads` (or the **+** button, or `sara chat --new`). History starts empty; what Sara *knows about you* is kept. `memory: false` / "New chat without memory" / `--private` also reads and writes no memories. Starting a thread resets language mirroring and any pending EMI read-back.
- **Edit:** archives that message and everything after it (kept for audit, never in a prompt again), then answers the new text. Memories learned from the edited-away messages are retracted too, and a value they had corrected comes back (edit away "actually it's Nashik" and Pune is the shop city again).
- **Retries are safe:** send a `client_message_id`; the same id in the same thread returns the existing message and triggers no second reply.

| route | what it does |
|---|---|
| `POST /api/threads` `{user_id, title?, memory?, thread_id?}` | new thread, becomes active (a client may mint its own `th_` id) |
| `GET /api/threads?user_id=` | list: title, preview, count, `active`, `memory` |
| `GET/PATCH /api/threads/{id}` | detail (`busy`, `on_call`) / rename |
| `POST /api/threads/{id}/activate` · `/archive` | make active / archive |
| `GET /api/threads/{id}/messages?upto=` | the thread's messages with ids |
| `POST /api/threads/{id}/messages` `{user_id, text, client_message_id?}` | send; returns `message_id`, `duplicate` |
| `POST /api/threads/{id}/messages/{mid}/edit` `{user_id, text}` | rewrite history from that message |
| `POST /api/threads/{id}/stop` | drop the draft in progress, send no reply |
| `GET /api/threads/{id}/context?upto=` | the assembled context, for inspection |
| `WS /ws?user_id=&thread_id=` · `POST /api/offer` `request_data.thread_id` | chat and calls bound to a thread (omit = the active one) |

Errors are always `{"error", "code"}`: `THREAD_NOT_FOUND` 404, `THREAD_ACCESS_DENIED` 403 (an id that is someone else's is **refused, never silently recreated**), `MESSAGE_NOT_FOUND` 404 (a message must belong to the thread in the path), `INVALID_ID` 400, `EMPTY_MESSAGE` 400.
`uv run sara chat [--thread th_… | --new | --private | --list]` does the same from a terminal. Older databases are migrated on first open: each user's existing messages become one thread.

## Chats API, saved messages, and who Sara is

**Routes.** `/api/chats` is the main name (the usual name for a chat resource); `/api/threads` is the same set under the original name. Everything in the table above works under both, plus:

| route | what it does |
|---|---|
| `GET /api/chats?user_id=&search=&limit=&page=` | `{data: [...], pagination: {limit, has_more, total_count}}`, newest first. Blank chats are left out except the one you are on; `search` matches titles and message text |
| `POST /api/chats {reuse_empty: true}` | "New chat": if the active chat is still blank it is reused (`reused: true`), so blank chats do not pile up |
| `DELETE /api/chats/{id}` | delete = archive (hidden from the list and every prompt, kept for audit) |
| `GET /api/chats/{id}/messages/{message_id}` | one message with its parts and metadata |
| `GET/PUT /api/profile` `{user_id, persona_gender: female\|male}` | API only: Sara's gender (default female; the UI has no switch) |
| `GET /chat/{id}` | the page, deep-linked to one chat (the address bar follows the chat you are in) |

**Every message is saved with typed parts and metadata** (the shape of a typical chat-message document: `content`, `parts`, `metadata`, timestamps). Over the API each message has `parts` (`text`, and a `tool-call` with the calculator's input and output) and `metadata`:

- *your message:* `input` (text | voice), `source` (web | api | call), `stt` (model, mode) for calls, `call_id`, and `answered_by` (the reply's id);
- *Sara's message:* the `llm` that wrote it (model, whether a backup model or a hedge was used), `usage` (tokens), `latency_ms` (prompt / first token / first sentence / total), `language`, `persona` (gender, voice), `tools`, the `guard` result (violations, regenerations, fallback, faults), `covers_message_ids`, and for calls the `stages_ms`, `tts`, `interrupted` and the sentence she had planned if she was cut off.

The page shows a tool chip ("EMI calculated ›", opens to the input and output) and a **details** link under each message.

**Chat titles** are written by the model after the first exchange: one small call per chat, a second only if the opener was too vague to name it ("go ahead"). A chat *without memory* makes no title call at all and keeps its first words. A title you typed is never replaced. `SARA_TITLES=0` turns it off.

**Who Sara is:** one companion, a woman, with one voice (`priya`), the same on chat and calls. The app has one user and no profile or gender picker, because the brief describes one Sara. Underneath, gender is a setting kept out of the cached prompt, so `PUT /api/profile` (API only) can make her a man; it changes these things and nothing else: the first-person Hindi grammar the model is told to use (the `SELF` line of the per-turn note, kept out of the shared cached prefix), the grammar the guard accepts, the canned lines (`persona.masculinize`), and the call voice (`SARA_TTS_VOICE` = priya, `SARA_TTS_VOICE_MALE` = shubh). Switching mid-chat is safe: the next reply is told the new grammar, and a sentence that still copies the old grammar from history is corrected before it is shown or spoken (measured with the real model: 3 of 3 replies switched on their own). The name, tone, facts and rules are the same for everyone.

**When the model stops answering.** There is now a real backup model (`gpt-5.4-mini`, a *different* model from the primary, `SARA_FALLBACK_MODEL=none` to disable), and the hedge goes to it. Measured with the main model forced to hang: the backup answered 3 of 3 call turns, first sentence in 2.2-2.4 s (an EMI turn with its tool round 5.4 s). On a call, the apology differs each time it happens and the third failure in a row ends the call, instead of repeating one line.

## How a call behaves

- **She stops when you talk over her** (after ~0.5 s of your voice, so a cough does not stop her) and answers once, covering everything you said, however many pieces it came in.
- **A "haan" or a noise does not derail her:** if nothing real follows, she picks up where she left off. A "haan" that answers her question is never dropped.
- **A half sentence** ("...EMI का", "...poochna hai ki") gets ~1 s more before she answers. A pause over ~1 s after a *complete* sentence still makes her start answering.
- **She never checks in or hangs up on someone who is talking** (check-in after 10 s of silence, goodbye 15 s later).
- **Her own voice coming back** through speakers is filtered, but **use headphones**: that guard is tested, real echo is not.
- Logs are quiet by default (`SARA_LOG=debug` for everything): you will see `caller:` and `sara:` lines.

## Where things are

```
sara/brain.py     one turn: language → forget → prompt → generate → guard   (the only thing both channels call)
sara/actor.py     per-user actor: 3 messages in a row, a message mid-reply, restart/commit rules
sara/store.py     SQLite: events (with a channel column), memories, calls, traces; the ONLY prompt read path
sara/guard.py     what code enforces on every reply (numbers, length, script, brush-offs, promises, gender)
sara/emi.py       exact EMI with Decimal; sara/numbers.py reads "dedh lakh", "2 rupaye sekda", Devanagari…
sara/memory.py    extraction, correction, forget (hard delete before the reply is generated)
sara/openai_llm.py OpenAI adapter (translates the brain's history both ways; spend guard)
sara/resilient.py deadlines, hedged request, retry, failover; one rule: nothing is retried after output reaches the caller
sara/voice/       core.py (pure Python, unit-tested) + pipeline.py (thin Pipecat adapter) + latency.py + check.py
kb/facts.yaml     29 sourced facts + 9 topics Sara is told she must NOT quote a figure for
scripts/          voice_loopback.py: the real voice pipeline with a synthetic caller
evals/            15 conversations (EN/HI/Hinglish), an oracle independent of the guard, a runner
docs/             design note, eval report, latency report, call-test protocol, claim→test ledger
```

## The documents

- [`docs/design-note.md`](docs/design-note.md): the design, and what the model is trusted with vs what code enforces
- [`docs/eval-report.md`](docs/eval-report.md): test conversations, pass/fail, honest status
- [`docs/latency-report.md`](docs/latency-report.md): stage breakdown for the call, what is measured and what isn't
- [`docs/test-calls.md`](docs/test-calls.md): the "find what breaks" protocol for calls
- [`docs/ledger.md`](docs/ledger.md): every claim in these docs → the test that backs it (or "not tested")

## Things I noticed that the brief didn't ask for

See `docs/ledger.md` §"Beyond the brief". Short version: "2 rupaye sekda" means 2% *a month*; a flat rate of
10% on a 5-year loan is really ~17.3% effective; numbers heard through speech-to-text must be read back before
an EMI is computed from them; Sara is a woman, so Hindi self-reference must be feminine; and she must never
promise a reminder or a call she cannot make.
