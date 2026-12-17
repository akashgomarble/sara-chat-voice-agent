# Design note: Sara

## The shape

```
 browser chat ─ws─┐                                   ┌─ Sarvam STT ← Silero VAD + Smart Turn ← browser mic
                  ├─► UserActor (1 per user) ─► Brain.run_turn() ◄─ SaraBrainProcessor ─┤
 browser call ─webrtc┘      │                      │                                  └─► Sarvam TTS → speaker
                            ▼                      ▼
                   SQLite: events(channel) · memories · calls · traces      kb/facts.yaml (sourced)
```

Chat and voice are adapters. Everything that makes Sara *Sara* happens in `Brain.run_turn`, reading one
place: `Store.prompt_view()`. That single read path is what makes "one person" testable: a fact said on a call
is in the next chat prompt because there is nowhere else a prompt could come from, and "forget" is provable
because it removes the fact from the only place prompts are built.

## One turn

language state → **forget check** (deterministic, before any generation) → prompt (cached persona + KB prefix, per-user memory, this thread's history from *both* channels,
per-turn directive) → generate with a `calc_emi` tool → **guard** (chat: whole reply, one regenerate, then repair or a templated line; voice: per sentence, so a bad sentence is replaced
*before* it is spoken) → commit → extract memories in the background.

## What the model is trusted with, and what code enforces

| | Trusted to the model | Enforced by code (and where) |
|---|---|---|
| **Tone** | warmth, phrasing, humour, when a message needs one sentence vs three | length cap and no-markdown (`guard.check`); the prompt asks for 1–3 sentences, code *rejects* a fourth |
| **Language** | wording in Hinglish vs Hindi vs English | *which* language: `lang.LangState` (sticky, 2-turn hysteresis, mirrors the user's script, an explicit "reply in English" wins instantly). The model is told, and the guard checks the script |
| **Money maths** | deciding *that* an EMI is wanted and extracting the user's numbers | the number itself: `emi.py` (Decimal). The tool refuses any amount, rate or tenure the user never said, a voice-heard number must be read back and confirmed first, and the reply must state the tool's figure (`emi_figure_missing`) |
| **Facts** | explaining a fact in her own words | every ₹ amount, %, year and date in a reply must come from the sourced KB, the user's own words, the tool output or a memory (`guard._number_violations`, compared by value, so "barah percent" = 12%). Topics with no verified figure are *listed to the model* so it says "no verified figure, here's where to check" |
| **Memory** | what is worth remembering, how to phrase it | storage, supersession on correction (old value never reaches a prompt), and **forget**: a synchronous hard delete of the memory *and* every event mentioning it in any script, run before the reply; a pure forget gets a template and never reaches the model |
| **Persona** | being warm and plain-spoken | Sara's feminine first-person Hindi grammar (a per-turn `SELF` line; the guard checks it and repairs a slip), banned "ask your CA" brush-offs, and unkeepable promises ("I'll remind you") are code checks |

**Not guaranteed by code:** a real number attached to the *wrong claim*; that the KB is right beyond its sources (0 of 29 facts human-verified); tone. A real model moved
one line in this table: `gpt-4.1-mini` assumed a *flat* rate nobody mentioned (₹12,333 vs ₹10,574), so only the user's words can now make a rate flat.

## Overlap: three messages in a row, or a message while she's replying

One asyncio actor per user. A message is persisted instantly, then the actor waits 1.2 s of quiet (4 s max). A new message *before commit* cancels the draft and restarts
over all pending messages; after 2 restarts the turn commits (no starvation). Commit is atomic. Invariants, checked over 25 random interleavings: each message is covered by
exactly one later reply, none out of order, one Sara turn per user at a time. Text typed during a call becomes the call's next turn.

## Memory and forget

Hand-rolled (one table, `status` + `superseded_by`), because the requirements are the interesting part: a correction must supersede, forget must be
provably complete, and an extraction running *while* a forget lands must not resurrect the fact (both hold `brain.mem_lock`; extraction discards
ops whose source event was redacted).

## Threads, messages, and who Sara is
A thread is one conversation (`th_<10 hex>`); a message is `<thread>:<seq>`. A turn's context is **that thread's history up to the triggering message**, plus the user's memories (none if the thread has memory off) and the per-turn note: nothing from another thread can reach a prompt, and chat and calls in a thread share it. Rules: a client may mint its own, someone else's id is refused (never recreated), a message must belong to the thread in the path, an edit archives from that message on, and retried sends are idempotent. Memories learned from edited-away messages are retracted.

Every message is stored with typed `parts` (text, calculator calls) and `metadata`: model, tokens, latency by stage, language, guard result, and for calls the speech stages and what was cut off. Chat titles are model-written after the first exchange. One person, one Sara: a woman, with one voice, on both channels. (Gender is kept out of the cached prefix, so an API setting can make her a man without touching anything else; the UI offers no switch.)

## When the model misbehaves

`ResilientLLM` wraps any model client with one rule: **the commit point is the first event handed to the caller.** Before it, failure is invisible:
on a call a second request starts alongside the first at 1.5 s and the first to answer wins (the loser is cancelled); 401/403 fails over,
429/5xx/timeouts retry, a 400 is not masked. After it nothing is retried silently: chat regenerates, voice keeps what was said and adds "sorry,
my line broke up". A reply cut off by `max_tokens` is never shown mid-word, a bad tool call returns a corrective message, and a barge-in
cancels the model request with the audio.

## Voice

Pipecat + SmallWebRTC in the same process. `SaraBrainProcessor` replaces the LLM service: it calls the same `brain.run_turn(channel="voice")` and sends each guarded sentence
to TTS as it exists. Digits are spoken as words; **only what was actually played is logged**. Turn-taking is mostly about *not* treating every sound as a turn:

- **Barge-in:** the caller's voice, once it lasts ~0.5 s, cuts Sara off; her model request and audio stop together (quiet within 0.8-1.1 s on real audio).
- **One reply for everything said:** a turn arriving while she drafts cancels the draft; one arriving while she speaks interrupts her; leftovers are answered together.
- **False alarms:** a lone "haan" or noise that interrupts her is not a request, so she resumes what the caller did not hear. A "haan" that answers her question is kept.
- **Half sentences** ("...EMI का") wait ~1 s; her own voice returning is filtered; she never checks in on, or hangs up on, someone who is talking.
- **Silence length was measured:** Smart Turn v3.2 fragmented a paused sentence in 3/3 runs; 1.0 s of silence kept it whole at 0.35-0.7 s pauses.

## What broke (and was fixed)

Tests alone missed the worst: **a person's real call showed barge-in never fired** (Pipecat ignores a second "turn start"), a stray fragment wiped the sentence before it, and a recogniser bias list I added invented "EMI". A real model found a Hindi "haan" that never confirmed an EMI and a correction lost to an id written "e2"; a real 3-minute model stall exposed one apology repeated forever and a "backup" that was the same model. Each has a regression test (`docs/test-calls.md` §3).

## What I cut, what is left, and the one thing I would do next

**Cut:** nothing from the chat harness. On voice I did not build a streaming recogniser or a smarter end-of-turn model, and did not run Claude (no credentials).
**Not verified:** a person has not run all 12 scripted calls (the author's real calls found and fixed the worst bugs, `docs/test-calls.md`); echo on open speakers is guarded in code, never observed; the
held-out set was in every eval run; 0 of 29 KB facts are human-verified. **Latency misses its target:** a plain turn is ~2.7 s from the caller's last sound, against 1.2 s. A pause over ~1 s after a complete sentence still makes her start answering. There is no auth: `user_id` is a plain parameter.

**The one improvement I would argue for: a streaming recogniser with a measured end-of-turn.** 1.0 s of every call turn is silence waiting to be sure the caller finished, and it is the part of the 2.7 s I can attack without a faster model. Smart Turn failed on a paused sentence 3 of 3 runs here and a shorter timeout split sentences, so the replacement has to be measured against the pause tests, not assumed.
