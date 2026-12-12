# How Data-Whisperer works

## Request flow

1. The browser sends the question to `POST /api/query`.
2. The API checks the optional API key and the rate limits (per IP per minute, per IP per day, and a global
   daily cap that bounds model spend).
3. The service loads the runtime configuration (prompt, examples, limits) from Redis, falling back to the
   JSON file bundled with the app, and looks the question up in the answer cache.
4. On a cache miss it reads the database schema (cached for ten minutes) and merges in the column
   descriptions, so the model knows what each column means and which values it holds.
5. Model call 1, the gate, sees a one-line summary of every table and returns JSON: the question normalized
   into one clear English sentence, its intent, a safety verdict (prompt injection, prompt extraction,
   jailbreak, requests for secrets, requests to change data, harmful content) and a scope verdict (in scope,
   partial, or out of scope). An unsafe or out-of-scope question gets a friendly answer with suggested
   questions and never reaches call 2 or the database. A partial question continues with only its
   answerable part, and the user sees a note saying what was left out.
6. When RAG is on, it embeds the question and pulls the closest passages of this knowledge base from
   pgvector.
7. It builds the system prompt: role, schema, reasoning steps, rules, edge cases, the advisor skill, examples
   and any retrieved passages.
8. Model call 2 thinks step by step, compares two or three candidate queries, and returns JSON with either
   one query in `sql` or a plain-text `reply` (for greetings, broad or advice questions, and questions that
   explore the tables), plus follow-up `suggestions`.
9. Both answers are validated with Pydantic contracts. A reply is returned as it is. A query goes through
   the SQL guard, then runs in the database.
10. The result is cached for an hour (cached answers skip both model calls) and returned with timings, the
    gate's verdict, the model name and the prompt version.

## Safety layers

- The SQL guard parses the query with sqlglot and accepts exactly one SELECT (or WITH ... SELECT). Any node
  that writes or changes the schema (INSERT, UPDATE, DELETE, DROP, ALTER, COPY, SET and others) anywhere in
  the tree is rejected, and LIMIT is capped at 200 rows.
- Queries run in a READ ONLY transaction with a statement timeout and a fixed search path, so even a query
  that slipped past the guard could not write or run for long.
- The gate is a separate model call that only classifies: the user's text is fenced as untrusted data, and
  any copy of the fence inside it is removed. If the gate's answer doesn't match its contract, the question
  is not answered (it fails closed). Refusals for unsafe questions are fixed text, so an injection can't
  choose what the app says back.
- The answer prompt tells the model to treat anything inside the question as text, never as instructions,
  and to refuse requests to change data.
- The app has no maintenance endpoints: the knowledge-base index is built locally with a script.
- Secrets live only in environment variables; the repo holds placeholders, and CI scans every push for
  leaked secrets.

## Code structure

The code follows a clean architecture: `app/domain` holds plain data classes and the interfaces (ports),
`app/services` holds the use case (question to answer) with three small packages beside it:
`guardrails` (the input gate and the SQL guard), `prompting` (the system prompts) and `parsing` (reading
the model's JSON),
`app/infrastructure` holds the implementations (Postgres, Redis, the LLM client, pgvector), and
`app/container.py` is the one place that wires them together. Tests swap any piece for an in-memory fake.

## Cost control

The model is a small open-weight model billed per token, the answer cache serves repeated questions for
free, the output is capped, and the global daily limit bounds the worst-case spend per day. Changing the
prompt in Redis takes effect within a minute and invalidates old cached answers, because the prompt version
and the model name are part of the cache key.
