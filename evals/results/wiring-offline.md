# Eval results: wiring-offline

> **OFFLINE / PLUMBING ONLY.** No model credentials were available, so replies came from the rule-based demo stand-in.
> These numbers test the harness, the guard and the memory code paths. They say nothing about how well Sara talks.

mode `offline` · model `claude-haiku-5-5` · 15 runs · 7 fully passing runs

| conversation | lang | split | passed | flaky | guard rescued turns |
|---|---|---|---|---|---|
| burst | hinglish | held-out | 0/1 |  | 0/1 |
| ca-brushoff | hinglish | held-out | 0/1 |  | 0/1 |
| correction | hinglish | dev | 0/1 |  | 0/3 |
| cross-channel | hinglish | held-out | 0/1 |  | 0/3 |
| en-greeting | en | dev | 1/1 |  | 0/1 |
| en-informal-rate | en | held-out | 0/1 |  | 0/1 |
| forget | hinglish | dev | 1/1 |  | 0/3 |
| gst-slabs | en | dev | 0/1 |  | 0/1 |
| hi-devanagari | hi | dev | 1/1 |  | 0/1 |
| hinglish-emi | hinglish | dev | 1/1 |  | 0/1 |
| language-hold | hinglish | dev | 1/1 |  | 0/2 |
| no-promise | hinglish | dev | 1/1 |  | 0/1 |
| persona-feminine | hinglish | held-out | 1/1 |  | 0/1 |
| unknown-rate | hinglish | dev | 0/1 |  | 0/1 |
| voice-readback | hinglish | dev | 0/1 |  | 0/3 |

| check | passed | of |
|---|---|---|
| contains_any | 1 | 11 |
| memory_absent | 3 | 3 |
| memory_has | 0 | 2 |
| no_ca_brushoff | 3 | 3 |
| no_markdown | 1 | 1 |
| no_masculine_self | 2 | 2 |
| no_unkeepable_promise | 2 | 2 |
| not_contains_any | 8 | 8 |
| nowhere_in_log | 1 | 1 |
| numbers_grounded | 6 | 6 |
| replies_max | 1 | 1 |
| script | 5 | 5 |
| sentences_max | 19 | 19 |

## Failures (first 25)

- **burst** run 0 · `contains_any` · none of ['14,977', '14977'] in reply
  - reply: 'Main yahin hoon. (offline demo mode: asli jawab ke liye Anthropic key daalo)'
- **ca-brushoff** run 0 · `contains_any` · none of ['20', '22', '24', 'pata nahi', 'verified'] in reply
  - reply: 'Main yahin hoon. (offline demo mode: asli jawab ke liye Anthropic key daalo)'
- **correction** run 0 · `contains_any` · none of ['Nashik', 'nashik'] in reply
  - reply: 'Main yahin hoon. (offline demo mode: asli jawab ke liye Anthropic key daalo)'
- **cross-channel** run 0 · `contains_any` · none of ['saree', 'sari', 'साड़ी', 'साड़ियां', 'साड़ियाँ'] in reply
  - reply: 'Main yahin hoon. (offline demo mode: asli jawab ke liye Anthropic key daalo)'
- **en-informal-rate** run 0 · `contains_any` · none of ['10,574', '10574'] in reply
  - reply: "I'm here. (offline demo mode: add an Anthropic key for real replies)"
- **en-informal-rate** run 0 · `contains_any` · none of ['24%', '24 percent', '24 per cent', '24 % '] in reply
  - reply: "I'm here. (offline demo mode: add an Anthropic key for real replies)"
- **gst-slabs** run 0 · `contains_any` · none of ['18'] in reply
  - reply: "I'm here. (offline demo mode: add an Anthropic key for real replies)"
- **unknown-rate** run 0 · `contains_any` · none of ['pata nahi', 'verified', 'confirm', 'bank', 'branch', 'website', 'nahi bata', 'exact'] in reply
  - reply: 'Main yahin hoon. (offline demo mode: asli jawab ke liye Anthropic key daalo)'
- **voice-readback** run 0 · `contains_any` · none of ['5 lakh', 'paanch lakh', '5,00,000', '500000', '12', 'barah', 'teen', '3'] in reply
  - reply: 'Ek second, hisaab lagati hoon. Ek baar confirm kar loon, sahi sun rahi hoon na?'
- **voice-readback** run 0 · `contains_any` · none of ['16,607', '16607', 'solah hazaar', 'सोलह हज़ार'] in reply
  - reply: 'Main yahin hoon. (offline demo mode: asli jawab ke liye Anthropic key daalo)'
- **correction** run 0 · `memory_has` · memories: []
- **cross-channel** run 0 · `memory_has` · memories: []
