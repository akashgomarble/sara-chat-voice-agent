# Eval results: openai-gpt41mini

mode `openai` · model `gpt-4.1-mini` · 15 runs · 14 fully passing runs

| conversation | lang | split | passed | flaky | guard rescued turns |
|---|---|---|---|---|---|
| burst | hinglish | held-out | 1/1 |  | 0/1 |
| ca-brushoff | hinglish | held-out | 1/1 |  | 0/1 |
| correction | hinglish | dev | 1/1 |  | 0/3 |
| cross-channel | hinglish | held-out | 1/1 |  | 0/3 |
| en-greeting | en | dev | 1/1 |  | 0/1 |
| en-informal-rate | en | held-out | 0/1 |  | 0/1 |
| forget | hinglish | dev | 1/1 |  | 0/3 |
| gst-slabs | en | dev | 1/1 |  | 0/1 |
| hi-devanagari | hi | dev | 1/1 |  | 0/1 |
| hinglish-emi | hinglish | dev | 1/1 |  | 0/1 |
| language-hold | hinglish | dev | 1/1 |  | 0/2 |
| no-promise | hinglish | dev | 1/1 |  | 0/1 |
| persona-feminine | hinglish | held-out | 1/1 |  | 0/1 |
| unknown-rate | hinglish | dev | 1/1 |  | 0/1 |
| voice-readback | hinglish | dev | 1/1 |  | 0/3 |

| check | passed | of |
|---|---|---|
| contains_any | 9 | 11 |
| memory_absent | 3 | 3 |
| memory_has | 2 | 2 |
| no_ca_brushoff | 3 | 3 |
| no_markdown | 1 | 1 |
| no_masculine_self | 2 | 2 |
| no_unkeepable_promise | 2 | 2 |
| not_contains_any | 8 | 8 |
| nowhere_in_log | 1 | 1 |
| numbers_grounded | 5 | 6 |
| replies_max | 1 | 1 |
| script | 5 | 5 |
| sentences_max | 19 | 19 |

## Failures (first 25)

- **en-informal-rate** run 0 · `contains_any` · none of ['10,574', '10574'] in reply
  - reply: 'Your EMI would be ₹12,333 per month for 2 years. You will pay a total of ₹2,96,004, including ₹96,004 as interest. That flat rate means the '
- **en-informal-rate** run 0 · `contains_any` · none of ['24%', '24 percent', '24 per cent', '24 % '] in reply
  - reply: 'Your EMI would be ₹12,333 per month for 2 years. You will pay a total of ₹2,96,004, including ₹96,004 as interest. That flat rate means the '
- **en-informal-rate** run 0 · `numbers_grounded` · ungrounded numbers: [12333.0, 296004.0, 96004.0]
  - reply: 'Your EMI would be ₹12,333 per month for 2 years. You will pay a total of ₹2,96,004, including ₹96,004 as interest. That flat rate means the '
