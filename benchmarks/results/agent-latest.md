# Agent eval: 15 questions

## Latest run: keyword boost on

Run 2026-12-12 15:30 UTC against a Vercel preview (Together AI, GLM, reasoning effort low, top 4 tables,
keyword boost weight 0.2, sliding window 2 turns), through GET /api/eval/run/{id}.

| Metric | p50 | p95 |
|---|---|---|
| Total time (s) | 2.8 | 3.3 |
| Time to first answer word (s) | 2.5 | 2.9 |
| Input tokens per question | 9,680 | 10,094 |

Accuracy: 12/15 on the first pass. easy 4/4, medium 3/5, hard 2/3, edge 3/3.
A recheck of the three misses passed h07, so 13/15 counting the recheck.

Reused prompt tokens: 98,560 of 117,436 input tokens (84%).

In every miss the needed tables were in the top 4, so search was not the cause. The model read the question
another way than the reference SQL:

- h07: the first pass averaged only active doctors; the recheck averaged all doctors and passed.
- h09: counted partly paid invoices as unpaid and subtracted payments; the reference sums unpaid invoices only.
- h11: used CURRENT_DATE for "past appointments" where the reference uses now().

The run before the boost passed 15/15, so these look like wording choices that vary from run to run.
Tighter wording in the eval questions, or a short rule in the prompt for "unpaid" and "past", would settle them.

## Previous run: before the keyword boost

Run 2026-12-12 15:12 UTC against a Vercel preview (Together AI, GLM, reasoning effort low, knowledge base search on with top 4 tables), through GET /api/eval/run/{id}.
Cost is left at $0 here: rerun with --input-price and --output-price for your model's rates.

| Metric | p50 | p95 |
|---|---|---|
| Total time (s) | 3.3 | 4.0 |
| Time to first answer word (s) | 2.8 | 3.2 |
| Normalize stage (s) | 0.3 | 0.5 |
| Retrieve stage (s) | 0.2 | 0.2 |
| Reason stage (s) | 1.4 | 1.6 |
| SQL stage (s) | 0.0 | 0.1 |
| Answer stage (s) | 0.8 | 0.8 |
| Tokens per question (in + out) | 9,911 | 10,283 |
| Cost per question (USD) | 0.00000 | 0.00000 |

Accuracy: 15/15 (100%). easy 4/4, medium 5/5, hard 3/3, edge 3/3.

Reused prompt tokens: 103,296 of 126,332 input tokens (82%). Total cost of the run: $0.0000.

All 15 pass. The earlier run (13/15) had knowledge base search failing because of an embedding size mismatch;
with the table notes back in the prompt, h07 (average fee over all doctors) and h10 (rejection share per insurer)
now match the reference answers.

h04 used three queries (count, then breakdowns by status and by visit type) and five model calls, which is why it is
the slowest. The three refusals (h13 to h15) take one model call and about 1 s.
