# LLM SQL Chatbot

Ask a question about a PostgreSQL database in plain English and get back the SQL, the rows and how long
each step took. It runs on an **open-weight model** behind any OpenAI-compatible endpoint (self-hosted
llama.cpp, Ollama, vLLM, or a hosted open-weight provider such as Groq's `gpt-oss`).

```
"Top 3 products by revenue, excluding cancelled orders"
  -> SELECT p.name, SUM(o.quantity * p.price) AS revenue FROM orders o JOIN products p ... LIMIT 3
  -> 3 rows, 0 ms from cache or about a second from the model
```

## What changed in v2

The first version (Aug 2025) was a FastAPI + Groq `llama3-8b-8192` + React assignment. The April 2026
revamp added RAG, several LLM providers, Redis and a Streamlit UI, but it could not run anywhere except
the author's laptop. v2 is a rewrite around one clean use case.

| Problem in the old code | Fix in v2 |
|---|---|
| `.gitignore` had `models/`, so `app/models/schemas.py` was never committed and every import failed | Weights ignore is anchored to `/inference/models/`; models live in `app/domain` |
| Default model `llama3-8b-8192` was retired by Groq | Model is config (`LLM_MODEL`); any OpenAI-compatible open-weight endpoint |
| Vercel project pointed at a `frontend/` folder that no longer existed, so every build failed | FastAPI app at the repo root (Vercel zero-config) and a static UI in `public/` |
| The React UI called `127.0.0.1:8000` with an API key in browser code | Same-origin UI, no key in the browser |
| Redis was required: an empty `REDIS_URL` broke every query | Redis is optional everywhere; memory fallbacks for cache, config and limits |
| ChromaDB + PyTorch for a 4-column schema, far over Vercel's bundle limit | Schema read live from `information_schema`, with hints from a JSON file |
| Regex-only SQL check, no row limit | `sqlglot` parse: one statement, `SELECT` only, forced `LIMIT`; READ ONLY transaction and statement timeout in Postgres |
| No tests | 28 unit and API tests, CI with lint, tests and a secret scan |

## Architecture

Clean architecture: the service depends only on interfaces (ports); infrastructure adapters implement
them; `app/container.py` is the one place that wires concrete classes.

```
public/index.html ── POST /api/query ──> FastAPI (app/api)
                                           │  rate limit (Redis or memory) · optional X-API-Key
                                           ▼
                                   TextToSQLService (app/services)
   runtime config ◀── Redis key sqlchat:config:runtime (fallback: config/runtime_config.json)
   answer cache   ◀── Redis or memory, key = prompt version + question
   schema         ◀── Postgres information_schema + data/schema_hints.json
   prompt         ──> PromptBuilder (CoT + tree-of-thought, rules, edge cases, few-shots)
   model          ──> OpenAICompatibleClient (llama.cpp / Ollama / vLLM / Groq)
   guard          ──> SQLGuard (sqlglot: single read-only SELECT, LIMIT)
   execute        ──> PostgresQueryExecutor (READ ONLY tx, statement timeout)
```

```
app/
  api/             routes, request/response schemas, dependencies, error handlers
  core/            settings (pydantic-settings), logging, exceptions
  domain/          entities (dataclasses) and ports (abstract interfaces)
  services/        TextToSQLService, PromptBuilder, SQLGuard
  infrastructure/  llm, database, cache, config, ratelimit, redis client
  container.py     composition root
  main.py          FastAPI app factory (Vercel entrypoint: app.main:app)
config/runtime_config.json   prompt, few-shots, generation and rate limits (seed for Redis)
data/schema_hints.json       column descriptions and example values for the prompt
db/seed.sql                  demo schema: customers, products, orders
public/index.html            the UI (served by Vercel's CDN)
benchmarks/                  latency and accuracy benchmark
inference/                   optional self-hosted model container (llama.cpp + Qwen2.5-Coder GGUF)
scripts/seed_config.py       push / show / diff the runtime config in Redis
tests/                       unit and API tests with in-memory fakes
```

## Run it locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env          # then fill in DATABASE_URL and the LLM settings
psql "$DATABASE_URL" -f db/seed.sql   # or set SEED_DEMO_DATA=true
uvicorn app.main:app --reload # open http://localhost:8000
pytest -q
```

For a local model: `ollama serve` and `ollama pull qwen2.5-coder:1.5b`, then
`LLM_BASE_URL=http://localhost:11434/v1` and `LLM_MODEL=qwen2.5-coder:1.5b`. Or run `inference/` with Docker.

## Configuration

Environment variables (see `.env.example`):

| Variable | Purpose |
|---|---|
| `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` | Any OpenAI-compatible open-weight endpoint |
| `DATABASE_URL` (or `DB_URL`) | Postgres; `postgres://` and `sslmode` URLs from Neon work as they are |
| `REDIS_URL` | Optional. Enables the shared cache, live config and global rate limits |
| `SEED_DEMO_DATA` | Create the demo tables on startup if they are missing |
| `API_KEY` | Optional. When set, `/api/query` needs the `X-API-Key` header |

### Prompts and settings live in Redis

Everything about behaviour (the prompt, few-shots, edge cases, generation settings, rate limits, row
cap) is one JSON document. The app reads it from Redis on each request (cached in-process for 60 s) and
falls back to `config/runtime_config.json`, so you can change the prompt without a redeploy:

```bash
python -m scripts.seed_config diff   # what would change
python -m scripts.seed_config push   # validate and upload config/runtime_config.json
python -m scripts.seed_config show
```

Bump `prompt.version` when you edit the prompt: it is part of the cache key, so old answers expire at once.

### Prompt design

The system prompt is assembled from the config: a role, the live schema with hints, a reasoning recipe
(chain of thought, then a small tree of thought: draft two or three candidate queries, check each against
the schema and the question, keep the best), rules, edge cases (write requests, unanswerable questions,
ambiguity, misspelled names, other languages, prompt injection), the output format (`<thinking>` then
`<sql>`) and eight worked few-shot examples. Refusals come back as
`SELECT 'not_allowed' | 'unanswerable' AS error, '<reason>' AS reason`, which the UI shows as a notice.
Set `reasoning_mode` to `direct` to drop the reasoning for faster, cheaper answers.

### Rate limits

Fixed-window counters in Redis (memory without Redis): per IP per minute, per IP per day and a global
daily cap. The defaults (5 / 20 / 80) keep a public demo inside the Groq free plan's daily token budget;
raise them in Redis when you self-host. Over the limit the API returns 429 with a plain message.

## Benchmark

`python -m benchmarks.run_benchmark --mode oracle|service|http` runs 18 questions (easy, medium, hard
joins and aggregates, and three refusals) and reports p50/p95 latency and execution accuracy (rows
compared with a reference query). Each question runs twice: a cold pass and a cached pass.

**Pipeline without the model** (`--mode oracle`, local Postgres 16 and Redis 7, Dec 12 2026):

| Slice | Runs | Accuracy | p50 ms | p95 ms |
|---|---|---|---|---|
| cache miss (config + schema + prompt + guard + Postgres) | 21 | 21/21 | 10 | 12 |
| cache hit (Redis) | 15 | 15/15 | <1 | <1 |

So everything around the model adds about 10 ms, and a repeated question skips the model entirely.

**With the model:** pending. Model weights could not be downloaded in the environment that built v2, so
end-to-end numbers are not in yet. Run `--mode service` against your endpoint, or `--mode http --url
<deployment> --delay 13` against the live site (the delay respects the per-minute limit), and paste the
table from `benchmarks/results/<mode>-latest.md` here.

## Deploy (cheapest setup)

| Piece | Service | Cost |
|---|---|---|
| App + UI | Vercel Hobby (FastAPI zero-config, `public/` on the CDN) | Free |
| Database | Neon Free (Vercel integration adds `DATABASE_URL`) | Free |
| Redis | Upstash for Redis free (Vercel integration adds `REDIS_URL`) | Free |
| Model, demo | Groq free plan, `openai/gpt-oss-20b` (open weights) | Free within its daily limits |
| Model, self-hosted | `inference/` on Cloud Run CPU, Qwen2.5-Coder-1.5B Q4_K_M, scale to zero | About $0 inside Cloud Run's free tier, then under $0.001 a query |
| Model, bigger | Qwen2.5-Coder-7B on a Cloud Run L4 GPU | About $0.67 an hour while awake |

Steps: import the repo in Vercel (root directory = repo root), add the Neon and Upstash integrations, set
`LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` and `SEED_DEMO_DATA=true` for the first deploy, then run
`python -m scripts.seed_config push` once with the Upstash `REDIS_URL`. For self-hosting see
`inference/README.md`.

## Security

- Generated SQL must parse as one `SELECT`; writes, DDL, `SELECT INTO`, `SET`, `COPY` and multiple
  statements are rejected before they reach the database, and the database runs it in a READ ONLY
  transaction with a statement timeout. Use a read-only database role in production (example in `db/seed.sql`).
- No secrets in the repo: only `.env.example` with placeholders is tracked, and CI runs gitleaks on every push.
- The UI renders results with `textContent`, so data from the database cannot inject HTML.
