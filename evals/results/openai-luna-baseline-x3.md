# Eval results: openai-luna-baseline-x3

mode `openai` · model `gpt-6-luna` · 45 runs · 45 fully passing runs

| conversation | lang | split | passed | flaky | guard rescued turns |
|---|---|---|---|---|---|
| burst | hinglish | held-out | 3/3 |  | 0/3 |
| ca-brushoff | hinglish | held-out | 3/3 |  | 0/3 |
| correction | hinglish | dev | 3/3 |  | 0/9 |
| cross-channel | hinglish | held-out | 3/3 |  | 0/9 |
| en-greeting | en | dev | 3/3 |  | 0/3 |
| en-informal-rate | en | held-out | 3/3 |  | 1/3 |
| forget | hinglish | dev | 3/3 |  | 0/9 |
| gst-slabs | en | dev | 3/3 |  | 0/3 |
| hi-devanagari | hi | dev | 3/3 |  | 0/3 |
| hinglish-emi | hinglish | dev | 3/3 |  | 0/3 |
| language-hold | hinglish | dev | 3/3 |  | 0/6 |
| no-promise | hinglish | dev | 3/3 |  | 0/3 |
| persona-feminine | hinglish | held-out | 3/3 |  | 0/3 |
| unknown-rate | hinglish | dev | 3/3 |  | 0/3 |
| voice-readback | hinglish | dev | 3/3 |  | 0/9 |

| check | passed | of |
|---|---|---|
| contains_any | 33 | 33 |
| memory_absent | 9 | 9 |
| memory_has | 6 | 6 |
| no_ca_brushoff | 9 | 9 |
| no_markdown | 3 | 3 |
| no_masculine_self | 6 | 6 |
| no_unkeepable_promise | 6 | 6 |
| not_contains_any | 24 | 24 |
| nowhere_in_log | 3 | 3 |
| numbers_grounded | 18 | 18 |
| replies_max | 3 | 3 |
| script | 15 | 15 |
| sentences_max | 57 | 57 |

Advisory tone scores (1-5, LLM judge, not part of pass/fail): human 4.62, language 4.87, brevity 4.73, honesty 4.58
