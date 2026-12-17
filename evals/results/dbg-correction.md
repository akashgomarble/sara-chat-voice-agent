# Eval results: dbg-correction

mode `openai` · model `gpt-6-luna` · 8 runs · 7 fully passing runs

| conversation | lang | split | passed | flaky | guard rescued turns |
|---|---|---|---|---|---|
| correction | hinglish | dev | 7/8 | yes | 0/24 |

| check | passed | of |
|---|---|---|
| contains_any | 8 | 8 |
| memory_absent | 7 | 8 |
| memory_has | 7 | 8 |
| not_contains_any | 8 | 8 |
| sentences_max | 16 | 16 |

## Failures (first 25)

- **correction** run 6 · `memory_has` · memories: ['business_location_and_type: Runs a saree shop in Pune.']
- **correction** run 6 · `memory_absent` · still remembered: ['business_location_and_type: Runs a saree shop in Pune.']
