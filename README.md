# LLM SQL Chatbot

Ask a question about a PostgreSQL database in plain English and get back the answer as a table, along
with the SQL that produced it. The SQL is written by an open-weight model and checked before it runs,
so the chatbot can only read data, never change it.

It also talks. Ask "what can I ask you?", ask something broad like "how are we doing?", or ask for
advice, and it answers in plain text, suggests specific questions, and offers follow-ups after every
answer.

Try questions like:

- "Which city has the most customers?"
- "Top 3 products by revenue, excluding cancelled orders"
- "Customers who never placed an order"

The demo database is a small store with `customers`, `products` and `orders`.

## Run it locally

You need Python 3.11+, a Postgres database and an OpenAI-compatible model endpoint.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env                  # fill in DATABASE_URL and the LLM_* settings
psql "$DATABASE_URL" -f db/seed.sql   # or set SEED_DEMO_DATA=true in .env
uvicorn app.main:app --reload         # open http://localhost:8000
```

A free local model: install [Ollama](https://ollama.com), run `ollama pull qwen2.5-coder:1.5b`, then set
`LLM_BASE_URL=http://localhost:11434/v1` and `LLM_MODEL=qwen2.5-coder:1.5b`.

Run the tests with `pytest -q`.

## Settings

All settings are environment variables; `.env.example` lists them with placeholders.

| Variable | What it does |
|---|---|
| `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` | The model endpoint, for example Together AI (`https://api.together.ai/v1`, `zai-org/GLM-5.3-Flash`), Groq or your own server |
| `DATABASE_URL` | The Postgres database to answer questions about |
| `REDIS_URL` | Optional. Shared cache, live prompt settings and daily limits |
| `DB_SCHEMA` | Postgres schema to answer questions about (default `public`) |
| `SCHEMA_HINTS_PATH` | JSON file of column descriptions for that schema |
| `RUNTIME_CONFIG_PATH` | Prompt, examples and limits file (default `config/runtime_config.json`) |
| `SEED_DEMO_DATA` | `true` creates the small shop demo tables on first start |
| `API_KEY` | Optional. When set, API calls need the `X-API-Key` header |
| `RAG_ENABLED`, `EMBEDDING_MODEL` | Let the chatbot answer questions about the app itself from `docs/knowledge_base` (see below) |

The prompt, examples and limits live in `config/runtime_config.json`. With Redis set, upload changes
without redeploying:

```bash
python -m scripts.seed_config push   # also: show, diff
```

## Deploy on Vercel (free)

1. Import this repo in Vercel; the framework is FastAPI and the root directory is the repo root.
2. In the project's Storage tab, add **Neon** (Postgres) and **Upstash** (Redis). They set
   `DATABASE_URL` and `REDIS_URL` for you.
3. Add `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` and `SEED_DEMO_DATA=true`, then redeploy.
4. Optional: run `python -m scripts.seed_config push` once with the Upstash `REDIS_URL`.

To host the model yourself on Google Cloud Run, see `inference/README.md`.

## API

- `POST /api/query` with `{"question": "..."}` returns the SQL, columns, rows and timings
- `GET /api/schema` lists the tables and columns the model sees
- `GET /api/health` reports whether the model and Redis are reachable
- `GET /api/examples` lists example questions for the loaded dataset
- `GET /docs` is the interactive API reference

## How a question is answered

Two model calls, both returning JSON that is validated with Pydantic (`app/domain/contracts.py`):

1. **Gate** (`app/services/guardrails/input_guard.py`): normalizes the question, checks it for safety (prompt injection,
   prompt extraction, jailbreaks, requests for secrets, requests to change data, harmful content) and decides
   its scope: in scope, partial, or out of scope. Unsafe or out-of-scope questions get a friendly answer with
   suggested questions and stop here. A partial question continues with only its answerable part. If the
   gate's output doesn't match the contract, the request fails closed.
2. **Answer**: returns either one SQL query or a plain-text reply (greetings, "what tables do you have?",
   broad or advice questions), plus follow-up suggestions. SQL goes through the SQL guard and runs read-only.

Cached answers skip both calls. The gate's prompt, examples and domain description live in the runtime
config (`gate` block), so they can be edited in Redis without a redeploy. To measure it against your model,
run `python -m benchmarks.run_guardrail_eval` (26 cases: injections, out-of-scope, partial and normal
questions).

## Healthcare test dataset

A mock hospital dataset for testing: 19 tables (directories such as doctors and patients, logbooks
such as appointments and lab orders, ledgers such as invoices, claims and payments), 1,200 patients,
100 doctors and about 53,000 rows. All of it is generated, so no real person is in it.

```bash
pip install -r requirements.txt
python -m scripts.seed_healthcare            # loads into a separate "healthcare" schema
python -m scripts.seed_healthcare --reset    # drops and rebuilds that schema
python -m scripts.seed_healthcare --dry-run  # shows row counts, touches nothing
```

The script reads `DATABASE_URL` from `.env`, refuses to touch `public`, and leaves other tables alone.
The same seed gives the same data, with dates placed around the day you run it. To point the app at it:

```bash
DB_SCHEMA=healthcare
SCHEMA_HINTS_PATH=data/healthcare_schema_hints.json
RUNTIME_CONFIG_PATH=config/runtime_config.healthcare.json
```

Simple evals: `python -m benchmarks.run_benchmark --questions benchmarks/healthcare_questions.json`
(15 questions, 3 of them requests the app must refuse).

## Knowledge base (RAG)

`docs/knowledge_base/` explains the project in plain markdown: what it is, how it works, the healthcare
dataset, every column, and how it is evaluated. The chatbot answers questions about itself from it.
The embeddings live in the same Postgres, in a `rag.kb_chunks` table (pgvector, which Neon supports).
They come from `all-MiniLM-L6-v2` (384 dimensions), run locally with fastembed on ONNX, so no embeddings
API or key is needed. The live app embeds each question with the same model; it downloads the model
(about 90 MB) on its first search after a cold start.

Build or refresh the index locally after the docs change, with `DATABASE_URL` in `.env`:
`python -m scripts.build_rag_index` (`--dry-run` shows the chunks first). Then set `RAG_ENABLED=true`.
There is no endpoint for this on purpose. The column reference is generated from the hints JSON with
`python -m scripts.build_rag_index --write-column-docs`.

## Limits

Each visitor can ask 5 questions a minute and 20 a day, and the site answers 80 a day in total, and answers
are capped at 3,000 output tokens, so the model bill stays small. Results are capped at 200 rows and queries stop after 5 seconds.

## Project layout

```text
app/
  api/              FastAPI routes, request/response schemas, error handlers
  core/             settings, logging, exceptions
  domain/           data classes, ports (interfaces) and the Pydantic contracts for model output
  services/
    text_to_sql_service.py   the use case: question in, answer out
    guardrails/     input gate (call 1) and SQL guard
    prompting/      system prompts for both calls
    parsing/        reading the model's JSON (and the older tag format)
  infrastructure/   adapters: Postgres, Redis, cache, rate limits, LLM client, RAG (pgvector + fastembed)
  container.py      wires everything together
config/             runtime prompt configs (store demo and healthcare)
data/               column descriptions (schema hints) per dataset
db/                 SQL for the demo and healthcare datasets
docs/knowledge_base/  markdown the chatbot answers project questions from
scripts/            seed the healthcare data, push config to Redis, build the RAG index
benchmarks/         question sets, the benchmark and the guardrail eval
inference/          optional self-hosted model on Cloud Run
public/             the chat page
tests/              unit, route and regression tests
```

## Benchmark

`python -m benchmarks.run_benchmark --mode oracle|service|http` runs 18 test questions and reports
latency and accuracy. Without the model, the app adds about 10 ms per question and repeated questions
come back from the cache in under 1 ms (local Postgres 16 and Redis 7, December 2026).
