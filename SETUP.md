# Setting up Vaidya

This guide gets you from a fresh clone to a running chatbot, locally and on Vercel. For what the app is and
how it works, see the [README](README.md).

## What you need

| Piece | Free option | Used for |
|---|---|---|
| Python 3.11+ | | running the app and the scripts |
| Postgres with pgvector | [Neon](https://neon.tech) | the data you ask about, and the search index |
| OpenAI-compatible model API | [Together AI](https://together.ai) (GLM), or Ollama locally | writing SQL and answers |
| Embeddings API | Gemini `gemini-embedding-001` through Google's OpenAI-compatible endpoint | the table-notes search |
| Redis (recommended) | [Upstash](https://upstash.com) | answer jobs, conversation memory, rate limits, live config |

Without Redis the app still runs, but jobs and memory live in one process only, so polling won't work on a
serverless host like Vercel.

## 1. Run it locally

```bash
git clone https://github.com/Aditya23770/llm-sql-chatbot.git && cd llm-sql-chatbot
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env                                    # then fill it in, see the table below
```

Fill in at least `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` and `DATABASE_URL`. Every setting is described
in `.env.example`. Never commit `.env`; it's in `.gitignore`.

## 2. Load the demo data

```bash
python -m scripts.seed_healthcare --dry-run   # shows row counts, touches nothing
python -m scripts.seed_healthcare             # creates a separate "healthcare" schema
```

It never touches the `public` schema, and the same seed always gives the same data. Then point the app at it
in `.env`:

```bash
DB_SCHEMA=healthcare
SCHEMA_HINTS_PATH=data/healthcare_schema_hints.json
RUNTIME_CONFIG_PATH=config/runtime_config.healthcare.json
```

To use your own database instead, set `DB_SCHEMA` to your schema and write a hints file (column
descriptions) and a schema rules file like the ones in `data/`. `python -m scripts.build_schema_rules`
drafts the rules from a live schema.

The table notes also carry each column's fixed values, what each value means and short notes on how to
filter it (for example, "outstanding" covers `unpaid` and `partially_paid`). Edit `ALLOWED_VALUES`,
`VALUE_MEANINGS` and `COLUMN_NOTES` in `scripts/build_schema_rules.py`, then run
`python -m scripts.build_schema_rules --offline` to rewrite the rules file without a database connection,
and rebuild the index (next step).

## 3. Build the search index

The app searches short notes about each table (pgvector, in the same Postgres) to pick the right tables.
Build it once, and again whenever the schema rules change:

```bash
python -m scripts.build_rag_index --dry-run   # shows the chunks it would embed
python -m scripts.build_rag_index             # embeds them into rag.kb_chunks
```

On a deployed app you can do the same with the admin endpoint (needs `ADMIN_TOKEN` set on the server).
Put your token in the `ADMIN_TOKEN` shell variable first, so it never sits in a file or your shell history:

```bash
read -rs ADMIN_TOKEN && export ADMIN_TOKEN     # paste the token, press Enter
curl -X POST https://YOUR-APP.vercel.app/api/admin/rag/rebuild -H "X-Admin-Token: $ADMIN_TOKEN"
```

The index and the live search must use the same `EMBEDDING_MODEL` and `EMBEDDING_DIMENSIONS`. If you change
either, rebuild. Until the index exists, the app still answers, just without the table notes.

## 4. Start it

```bash
uvicorn app.main:app --reload    # open http://localhost:8000
pytest -q                        # the test suite, no network needed
ruff check .                     # lint
```

## 5. Deploy on Vercel

1. Import the repo in Vercel. The framework is FastAPI and the root directory is the repo root.
2. Add Neon (Postgres) and Upstash (Redis) from the Storage tab, or paste your own `DATABASE_URL` and
   `REDIS_URL`. Use Upstash's TCP URL (`rediss://...`), not the REST URL.
3. Add the rest of the settings from `.env.example` under Settings > Environment Variables. Mark keys and
   URLs with passwords as sensitive.
4. Deploy, open `/api/health`, and check it reports `"llm": true` and `"redis": true`.
5. Run the index rebuild curl above once.

Optional: with `REDIS_URL` in your local `.env`, `python -m scripts.seed_config push --file
config/runtime_config.healthcare.json` uploads prompt and limit changes without a redeploy (`show` and `diff`
also work).

Question limits are counted per visitor IP address, plus one daily cap for everyone. Set
`RATE_LIMIT_PER_IP_PER_MINUTE`, `RATE_LIMIT_PER_IP_PER_DAY` and `RATE_LIMIT_GLOBAL_PER_DAY` in Vercel to change
them from the dashboard (redeploy to apply); they win over `rate_limits` in the runtime config, and 0 means no
limit. Days reset at midnight UTC. Only sending a question counts; loading the page and polling for the answer
don't. A question that gets refused doesn't count either, so retrying while blocked never makes it worse.
Devices on the same Wi-Fi or mobile network usually share one public IP, so they share one limit. Preview and
production keep separate counts (keys carry `VERCEL_ENV`; set `RATE_LIMIT_NAMESPACE` to choose your own).

The start page reads the `landing` block of the same config: `headings`, `pinned_questions` (always shown
first), `questions` (a random `show_questions` of them fill the rest) and `loader_lines`. Edit the file, or
push it to Redis as above, and the next visit picks it up.

The assistant's name and personality are in `prompt.persona` (`name`, `tagline`, `personality`,
`helps_with`, `cannot_help_with`). Every model call loads it through `prompts/persona.txt`, and the page title
uses the same name.

## Measure it

The evals call a deployed copy of the app. They need `EVAL_REFERENCE_ENABLED=true`, which turns on read-only
endpoints that serve the reference answers. **Set it on a preview deployment only, never on production.**

```bash
# Latency, tokens, cost and accuracy on the 15 benchmark questions
python -m benchmarks.run_agent_eval --url https://YOUR-PREVIEW.vercel.app \
    --input-price 0.10 --output-price 0.40      # USD per 1M tokens for your model

# Search quality: recall@k, precision@k, F1@k, hit@k (k = 1, 3, 4, 5), MRR, similarity scores and a threshold sweep
python -m benchmarks.run_retrieval_eval --url https://YOUR-PREVIEW.vercel.app

# Safety: injections, data-change requests, off-topic questions
python -m benchmarks.run_guardrail_eval
```

Results are written to `benchmarks/results/` (`agent-latest.md`, `retrieval-latest.md`, plus raw `.jsonl`).

How retrieval is scored: each benchmark question has a reference SQL query, and the tables it reads are the
right answer. Recall@k is the share of those tables found in the top k results; precision@k is the share of
the top k results that are needed. A one-table question can score at most 1/k on precision.

Tuning the search: `RAG_TOP_K` (default 4) sets how many table notes go into the prompt, and
`RAG_MIN_SIMILARITY` (default 0.55, 0 turns it off) drops notes whose score is below it; the best match is always kept. The
score is cosine similarity plus the keyword boost: `RAG_KEYWORD_WEIGHT` (default 0.2) times how well the
question's words match the table's name, its alternative words, its columns and its text. Rare words count more
than words most tables share. It only re-ranks; it never removes a table. Alternative words for each table live
in `data/healthcare_table_keywords.json` (`RAG_KEYWORDS_PATH`); edit them freely, no index rebuild needed.
The retrieval report prints each table's score, the highest cut that still keeps every needed table, and a sweep
of boost weights, so pick values from it. A missed table breaks the SQL, while an extra one only costs prompt
tokens, so favour recall.

Conversation memory: `SLIDING_WINDOW_SIZE` (default 2) is how many earlier question and answer turns the assistant
sees in a conversation.

If your previews are behind Vercel's sign-in wall, run the evals against a local server
(`--url http://localhost:8000`) with `EVAL_REFERENCE_ENABLED=true` in your local `.env`.

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| `/api/health` shows `"redis": false` | `REDIS_URL` is the REST URL, or has quotes or extra text around it |
| Answers never mention table notes; logs say the index size doesn't match | rebuild the index after changing the embedding model or size |
| "The assistant is not configured" | `DATABASE_URL` or the `LLM_*` settings are missing |
| 429 errors | you hit the per-visitor or daily limit (`RATE_LIMIT_*` variables, else the runtime config) |
