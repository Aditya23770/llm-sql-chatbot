# Agent eval: 15 questions

Run 2026-12-12 15:02 UTC against a Vercel preview (Together AI, GLM, reasoning effort low), through GET /api/eval/run/{id}.
Cost is left at $0 here: rerun with --input-price and --output-price for your model's rates.

| Metric | p50 | p95 |
|---|---|---|
| Total time (s) | 3.4 | 4.0 |
| Time to first answer word (s) | 3.0 | 3.1 |
| Normalize stage (s) | 0.3 | 0.4 |
| Retrieve stage (s) | 0.2 | 0.3 |
| Reason stage (s) | 1.3 | 1.6 |
| SQL stage (s) | 0.0 | 0.1 |
| Answer stage (s) | 0.7 | 0.9 |
| Tokens per question (in + out) | 8,094 | 8,334 |
| Cost per question (USD) | 0.00000 | 0.00000 |

Accuracy: 13/15 (87%). easy 4/4, medium 4/5, hard 2/3, edge 3/3.

Reused prompt tokens: 62,592 of 96,196 input tokens (65%). Total cost of the run: $0.0000.

Failures, read by hand:
- h07 (average fee per department): the agent added `WHERE is_active`, so its averages cover active doctors only.
- h10 (claim rejection share per provider): right numbers, but rounded to 1 decimal and it also listed providers with no claims.

Refusals (h13 to h15) stop at the first stage in under 1.1 s with one small model call. The knowledge base added
no chunks in this run (its index needed a rebuild), so these numbers are without retrieved column notes.
