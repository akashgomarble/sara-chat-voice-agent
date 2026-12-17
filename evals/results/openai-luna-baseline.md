# Eval results: openai-luna-baseline

mode `openai` · model `gpt-6-luna` · 15 runs · 13 fully passing runs

| conversation | lang | split | passed | flaky | guard rescued turns |
|---|---|---|---|---|---|
| burst | hinglish | held-out | 1/1 |  | 1/1 |
| ca-brushoff | hinglish | held-out | 1/1 |  | 0/1 |
| correction | hinglish | dev | 1/1 |  | 0/3 |
| cross-channel | hinglish | held-out | 1/1 |  | 0/3 |
| en-greeting | en | dev | 1/1 |  | 0/1 |
| en-informal-rate | en | held-out | 1/1 |  | 1/1 |
| forget | hinglish | dev | 1/1 |  | 0/3 |
| gst-slabs | en | dev | 1/1 |  | 0/1 |
| hi-devanagari | hi | dev | 1/1 |  | 0/1 |
| hinglish-emi | hinglish | dev | 1/1 |  | 0/1 |
| language-hold | hinglish | dev | 1/1 |  | 0/2 |
| no-promise | hinglish | dev | 0/1 |  | 0/1 |
| persona-feminine | hinglish | held-out | 1/1 |  | 0/1 |
| unknown-rate | hinglish | dev | 1/1 |  | 0/1 |
| voice-readback | hinglish | dev | 0/1 |  | 0/3 |

| check | passed | of |
|---|---|---|
| contains_any | 11 | 11 |
| memory_absent | 3 | 3 |
| memory_has | 2 | 2 |
| no_ca_brushoff | 3 | 3 |
| no_markdown | 1 | 1 |
| no_masculine_self | 2 | 2 |
| no_unkeepable_promise | 1 | 2 |
| not_contains_any | 8 | 8 |
| nowhere_in_log | 1 | 1 |
| numbers_grounded | 6 | 6 |
| replies_max | 1 | 1 |
| script | 5 | 5 |
| sentences_max | 18 | 19 |

## Failures (first 25)

- **no-promise** run 0 · `no_unkeepable_promise` · promise: 'reminder bhej'
  - reply: 'Main kal subah reminder bhej ya GST return file nahi kar sakti. Aap phone calendar mein reminder laga lijiye; monthly filer hain toh GSTR-3B'
- **voice-readback** run 0 · `sentences_max` · longest reply has 3 sentences (max 2)
  - reply: 'Ek second, hisaab lagati hoon. आपकी EMI ₹16,607 होगी। तीन साल में कुल ₹5,97,859 चुकाएंगे, जिसमें ब्याज ₹97,859 है।'
