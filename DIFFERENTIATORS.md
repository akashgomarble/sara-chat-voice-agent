# What most candidates won't think of

The brief says it rewards judgement over polish, and it singles out problems a candidate finds on their own. Most submissions will cover the same baseline: memory as a table of facts, a debounce for bursts, an EMI tool, a latency number, and a reply-language switch. This file lists what goes beyond that, built from the shop owner's real world rather than from the brief's checklist.

Each item is tagged:
- **BUILD**: cheap enough to ship inside the 12 hours.
- **NOTE**: argue it in the design note or the follow-up call.

---

## A. Money as it really works in an Indore market

### 1. Informal interest quotes (BUILD, about 45 min). Probably the single strongest item.

Shop owners rarely say "18% p.a." They say:
- "**2 rupaye sekda**" or "do rupaye saikda": ₹2 per ₹100 **per month**, which is 24% a year.
- "**do takka**", "**teen paise**", "**2 percent mahina**".
- "**flat**" rates from moneylenders, NBFC agents and finance-shop schemes.

A generic EMI tool will either misread these or treat 2 as 2% a year, which gives a wildly wrong EMI. The plan:
- The EMI parser understands these idioms.
- Sara echoes the reading back: "2 rupaye sekda matlab saal ka 24%".
- She computes the reducing-balance EMI and shows the effective yearly rate of a flat quote.

The point to make on the call: "a 12% flat loan is really about 21%, and that's the most useful thing Sara can tell this user." It tests both being right about money and the Indore shop owner criterion.

### 2. Rates change during the assignment window (BUILD the freshness check; NOTE the story)

The brief is dated 24 Oct 2026. The RBI raised the repo rate by 50 bp to **6.00% on 4 Dec 2026**, and I confirmed this against the RBI release (prid=64116). Any model trained before that will confidently give the old rate.

This is the demo for "why rates never come from the model":
- Every fact in `facts.yaml` has `as_of` and `review_by` dates.
- `sara doctor` warns when a fact is past its review date.
- Sara says "as of 4 Dec".
- Show it live: ask the bare model, then ask Sara.

### 3. Don't promise what Sara can't do (BUILD, about 15 min)

LLM companions love to say "main 20 tareekh ko yaad dila dungi" ("I'll remind you on the 20th"). Sara has no reminders, so that is a broken promise to a person who has a real GST deadline. A guard rule blocks commitments she can't keep (remind, call back, send, file), and Sara offers what she can do instead. Almost nobody guards this, and it falls squarely under "what do you guarantee".

### 4. Know the calendar (BUILD, about 20 min)

Sara knows today's date relative to the GSTR-3B and other filing dates in the knowledge base. Around the 18th she can say "20 tareekh aa rahi hai, 3B ready hai?", but only when the user has already brought up GST or seems stressed. Bringing up money uninvited breaks the "friend first" rule. This is the difference between a friend who knows their trade and a chatbot.

---

## B. One Sara across two channels: the subtle parts

### 5. Numbers heard on a call can't be trusted like typed ones (BUILD, about 30 min)

Speech-to-text confuses "pachees" (25) with "pachaas" (50), and "dedh lakh" (1.5 lakh) with "do lakh" (2 lakh). If a misheard number goes into shared memory, chat inherits the error. So:
- Money numbers from voice are stored with `source=stt` and low confidence.
- Before any EMI calculation, Sara reads the inputs back: "Paanch lakh, baarah percent, teen saal, sahi?"
- A money number heard on a call is never used in a calculation until it has been confirmed.

Everyone will build shared memory. Almost nobody will notice that one channel produces noisier evidence than the other.

### 6. A call may be on speaker in the shop (BUILD as a prompt and policy rule, about 15 min; NOTE)

Chat is private. A call may be on speakerphone in front of customers, staff or family. Sara must not volunteer sensitive money details on a call, such as overdue loans, a CIBIL problem, or a debt the user mentioned in chat. She can say "Woh loan wali baat, chat pe baat karein ya abhi?" ("That loan thing: shall we talk about it on chat, or now?"). Being one Sara doesn't mean behaving identically everywhere; she has the same memory and adjusts her discretion to the channel. This is a strong design-note paragraph.

### 7. Time words have to be pinned to a date (BUILD, about 30 min)

"Shaadi agle hafte hai" ("the wedding is next week"), said on a call on 2 Dec, means nothing in a chat on 20 Dec unless it was turned into a date when it was said. So:
- Memory extraction converts relative dates using the event's timestamp.
- Memories that are events (wedding, filing, loan due) get an `event_date`.
- Once a date has passed, the memory becomes an open follow-up: Sara asks "shaadi kaisi rahi?" ("how did the wedding go?") instead of "wedding ki taiyari kaisi chal rahi?" ("how are the wedding preparations going?").

That is what "remembers like a friend" means, beyond "stores facts". It is also the most visible thing in the screen recording.

### 8. Sara is female and speaks Hindi (BUILD a check, about 20 min)

Hindi verbs agree with the speaker's gender. LLMs often slip into masculine first-person forms ("main karta hoon" instead of "main karti hoon"). Sara also doesn't know the user's gender, so she should default to "aap" and gender-neutral constructions, and never guess "bhaiya" or "didi". Plan:
- A deterministic regex flags Sara using masculine first-person verbs.
- The persona prompt defaults to "aap".
- Count the slips in the eval report.

Any native speaker on the panel will catch this within seconds. Most non-Hindi-aware builds will fail it.

### 9. Say numbers the way the user says them

Even when speaking Hindi, many urban Indian shop owners say numbers in English ("twenty-five thousand", "EMI sixteen thousand"). The verbaliser follows the number language the user used most recently, and always uses lakh and crore, never "500k" or "1.5 million".

### 10. A mid-burst correction after Sara has already replied (BUILD a test)

Debouncing covers "5 lakh… sorry 50 lakh" when both arrive within the window. It doesn't cover the case where Sara already answered for 5 lakh. Then she must retract explicitly ("Oh, 50 lakh? Toh EMI ₹1,07,… hogi, pehle wala ignore karo") rather than quietly answering the new question. One eval conversation covers this.

---

## C. Voice: "feels like a call" is more than one latency number

### 11. Measure how fast Sara stops when interrupted (BUILD, measured)

Everyone reports response latency. Almost nobody reports **interruption latency**: how long Sara keeps talking after the caller starts. Talking over someone for 800 ms feels rude. Report both, at p50 and p90.

### 12. Test on Indian network conditions (BUILD, 15 min)

Re-run the latency report under Chrome DevTools network throttling, a "Fast 4G" profile with added latency, and say how much worse it gets. Shop owners aren't on office fibre.

### 13. A dropped call resumes the same call (BUILD, about 20 min)

Calls drop all the time on Indian networks. A reconnect within 30 s continues the same `call_id` with "Haan, kat gaya tha, aap bol rahe the…" ("Yes, the call dropped, you were saying…") rather than a fresh greeting and a new call.

### 14. Automated callers with synthetic voices (BUILD if time allows; otherwise NOTE as the "one improvement")

Instead of only manual test calls:
- Generate caller audio with a different text-to-speech voice in Indian English, Hindi and Hinglish.
- Mix in shop noise.
- Feed it through the real pipeline.
- Measure speech-to-text word error rate on amounts, plus latency, automatically.

This turns "I made 12 test calls" into a repeatable regression suite, which speaks directly to the brief's "tests that catch what matters" criterion.

---

## D. Judgement signals for the design note

### 15. Cost per user (NOTE, 10 min to compute)

Give ₹ per active user per month for chat, assuming 20 messages a day, and ₹ per call-minute, based on actual token and audio usage from `turn_traces`. Sara's users are price-sensitive small businesses, and unit economics decide whether this product can exist. Interviewers rarely see this in a take-home.

### 16. A ledger linking every claim to a test (BUILD as a README table)

A table listing each claim, the test that proves it, and whether that test passes in CI, alongside a "not guaranteed" list. Most READMEs claim, and this one proves. It directly addresses "what is guaranteed, and how do they know?"

### 17. Sara keeps her own story straight (BUILD, 10 min)

A short persona file for Sara herself covers where she is "from", what she knows, and what she doesn't claim to be (no fake human backstory, honest that she's an AI if asked). Ask her the same personal question on chat and on a call: the answers must match. Nobody tests that the companion stays consistent with herself.

---

## How this fits into the 12 hours

Ship items 1, 3, 5, 7, 8, 11 and 16. Together they cost about 3 hours.

Take that time from the plan:
- Smart Turn tuning: use the vendor's own end-of-speech detection.
- KB down to 15 facts.
- 2 runs per conversation instead of 3.

Everything else goes into the design note, in a section called "What I noticed that the brief didn't ask for", with one line each.

For the "if finished early" pitch, choose between:
- **Item 14**, automated callers with synthetic voices: closes the voice testing gap.
- **Claim-level attribution** (see `PLAN.md`): closes the "right number, wrong claim" gap.

Pick whichever gap the follow-up seems to care about more.

### Sources

- [RBI press release on the 4 Dec 2026 repo rate decision](https://rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx?prid=64116)
- [Moneylife: RBI raises repo rate by 50bps to 6%](https://www.moneylife.in/article/rbi-raises-repo-rate-by-50bps-to-6-percentage-retains-calibrated-tightening-stance/82355.html)
