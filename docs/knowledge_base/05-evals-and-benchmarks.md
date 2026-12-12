# Evaluation and benchmarks

## Evals

`benchmarks/healthcare_questions.json` holds 15 questions with reference SQL: 4 easy, 5 medium, 3 hard and 3
edge cases. The edge cases check refusals: a request to delete no-show appointments, an opinion question
("who is the nicest doctor?") and a request to raise fees by 10%. An answer passes when its rows match the
reference query's rows; extra helpful columns are allowed.

## Benchmark modes

- oracle: answers with the reference SQL, which measures everything except the model (guard, database,
  cache). On the healthcare data, oracle mode scores 15/15 with a median of about 12 ms per question.
- service: runs the real model in-process against the database, which measures accuracy and model latency.
- http: calls a deployed app, which measures what a user sees, including network and rate limits.

Run one with `python -m benchmarks.run_benchmark --mode service --questions benchmarks/healthcare_questions.json`.

## Model choice

The production model is picked by running the service benchmark on a few low-cost open-weight models and
weighing accuracy against price per question and latency. The prompt is about 5,000 tokens and the output
is capped at 3,000 tokens, so a question costs roughly a tenth of a US cent on a small model.

## Tests

The unit and regression tests (`pytest -q`) cover the SQL guard, the prompt builder, the service flow
(cache, refusals, conversational replies, follow-ups), the API routes including the admin endpoint, the
knowledge-base chunking and the dataset generator's business rules. CI runs them, the linter and a
secret scan on every push.
