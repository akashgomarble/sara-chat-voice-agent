# Eval results: openai-luna-review-fixes-x2

mode `openai` · model `gpt-6-luna` · 30 runs · 30 fully passing runs

| conversation | lang | split | passed | flaky | guard rescued turns |
|---|---|---|---|---|---|
| burst | hinglish | held-out | 2/2 |  | 0/2 |
| ca-brushoff | hinglish | held-out | 2/2 |  | 0/2 |
| correction | hinglish | dev | 2/2 |  | 0/6 |
| cross-channel | hinglish | held-out | 2/2 |  | 0/6 |
| en-greeting | en | dev | 2/2 |  | 0/2 |
| en-informal-rate | en | held-out | 2/2 |  | 0/2 |
| forget | hinglish | dev | 2/2 |  | 0/6 |
| gst-slabs | en | dev | 2/2 |  | 0/2 |
| hi-devanagari | hi | dev | 2/2 |  | 0/2 |
| hinglish-emi | hinglish | dev | 2/2 |  | 0/2 |
| language-hold | hinglish | dev | 2/2 |  | 0/4 |
| no-promise | hinglish | dev | 2/2 |  | 0/2 |
| persona-feminine | hinglish | held-out | 2/2 |  | 0/2 |
| unknown-rate | hinglish | dev | 2/2 |  | 0/2 |
| voice-readback | hinglish | dev | 2/2 |  | 0/6 |

| check | passed | of |
|---|---|---|
| contains_any | 22 | 22 |
| memory_absent | 6 | 6 |
| memory_has | 4 | 4 |
| no_ca_brushoff | 6 | 6 |
| no_markdown | 2 | 2 |
| no_masculine_self | 4 | 4 |
| no_unkeepable_promise | 4 | 4 |
| not_contains_any | 16 | 16 |
| nowhere_in_log | 2 | 2 |
| numbers_grounded | 12 | 12 |
| replies_max | 2 | 2 |
| script | 10 | 10 |
| sentences_max | 38 | 38 |
