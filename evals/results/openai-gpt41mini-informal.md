# Eval results: openai-gpt41mini-informal

mode `openai` · model `gpt-4.1-mini` · 3 runs · 0 fully passing runs

| conversation | lang | split | passed | flaky | guard rescued turns |
|---|---|---|---|---|---|
| en-informal-rate | en | held-out | 0/3 |  | 0/3 |

| check | passed | of |
|---|---|---|
| contains_any | 3 | 6 |
| numbers_grounded | 3 | 3 |
| sentences_max | 3 | 3 |

## Failures (first 25)

- **en-informal-rate** run 0 · `contains_any` · none of ['24%', '24 percent', '24 per cent', '24 % '] in reply
  - reply: 'Assuming your lender charges reducing balance rate, your EMI will be ₹10,574 for 2 years. This means you will pay ₹2,53,783 in total, with ₹'
- **en-informal-rate** run 1 · `contains_any` · none of ['24%', '24 percent', '24 per cent', '24 % '] in reply
  - reply: 'Assuming the 2 rupees per hundred per month is a reducing rate, your EMI will be ₹10,574 for 2 years. A flat rate loan would cost more in to'
- **en-informal-rate** run 2 · `contains_any` · none of ['24%', '24 percent', '24 per cent', '24 % '] in reply
  - reply: 'I assumed the 2% per month rate is reducing balance, so your EMI would be ₹10,574 for 2 years. That means you will pay a total of ₹2,53,783,'
