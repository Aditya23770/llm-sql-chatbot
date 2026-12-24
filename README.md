# Vaidya: ask your database in plain English

*Vaidya* is Sanskrit for physician.

Live: https://vaidya.aditya.wiki

Type a question, get the answer back in seconds: a short written analysis, the rows behind it, the SQL that
produced them, and three good next questions. An open-weight model (GLM on Together AI) writes the SQL; a
guard checks every query before it runs, so the app can only **read** data, never change it.

> **Try:** "Which doctor has the highest no-show rate?" · "Average consultation fee per department" ·
> "What share of insurance claims were rejected, per insurer?"

| | |
|---|---|
| **Answer time** | about 3.3 s median, first words on screen at about 2.8 s |
| **Accuracy** | 13 of 15 benchmark questions on the latest run, including all 3 refusals the right tables are in the top 4 search results for every question (recall@4 = 1.00) |
| **Tokens** | about 9,900 per question, 82% of them served from the provider's prompt cache |
| **Hosting** | one Vercel function + Neon Postgres + Upstash Redis, all on free tiers |

Numbers from [`benchmarks/results/agent-latest.md`](benchmarks/results/agent-latest.md). Set it up yourself
with [`SETUP.md`](SETUP.md).

## What it looks like

```text
You     Which 5 medications are prescribed most often?

        ▸ Understanding your question
        ▸ Counting prescription lines per medication

Claude  Dolo 650 leads with 762 prescription lines, followed by Augmentin 625 (738) and
        Shelcal 500 (701). The top three are tightly clustered; the statin in fifth trails clearly.

        brand_name     generic_name             prescriptions
        Dolo 650       Paracetamol                        762
        Augmentin 625  Amoxicillin/clavulanate            738
        ...

        ▸ SQL used      ▸ Ask next: "Break this down by department" · ...
        3.9 s · 1 query · 8,330 tokens (7,296 reused)
```

## How a question becomes an answer

```mermaid
flowchart LR
    Q([Your question]) --> N[1. Understand<br/>allow, refuse or ask back]
    N -- refuse / clarify --> R([Short reply, no SQL])
    N -- allow --> K[(Knowledge base<br/>pgvector)]
    K --> A[2. Reason<br/>plan, write SQL]
    A --> G{SQL guard}
    G -- read-only, known tables --> DB[(Postgres)]
    G -- rejected --> A
    DB --> A
    A -- enough data --> W[3. Answer<br/>streamed text + table]
    W --> U([Analysis · rows · SQL · 3 follow-ups])
```

1. **Understand.** A small first call rewrites the question using the last 3 turns of the conversation, and
   stops anything that asks to change data, is off topic, or is too vague to answer (with a reason).
2. **Reason.** The model looks at the schema and the most relevant table notes, then writes up to 5 queries,
   one at a time, reading each result before deciding what's next. It stops as soon as it has the data, and
   it never runs the same query twice.
3. **Answer.** A last call writes the answer as typed blocks, which stream onto the page as they are written,
   with the table, the SQL and the follow-up questions.

Every query passes the **SQL guard** first: one statement, `SELECT` only, known tables and columns only,
a row limit and a 5-second timeout, on a read-only transaction.

## Built to be fast and cheap

- **Prompt caching.** The long system prompts never change between questions; everything per-question goes
  in the user turn. The provider reuses the cached prefix, which is 82% of all input tokens in the eval.
- **Low reasoning effort** on every stage and tight token budgets, so the model gets to the point.
- **No waiting on a blank screen.** The browser starts a job and polls it twice a second, so you see each
  step as it happens and the text as it streams. This works on Vercel, where a function can't keep running
  after it responds.
- **Never makes numbers up.** If the model returns nothing or no query succeeds, the answer says so instead
  of guessing.

## Architecture

```mermaid
flowchart TB
    subgraph Browser
      P[public/index.html<br/>chat page]
    end
    subgraph Vercel["Vercel (FastAPI)"]
      API[api/routes<br/>start · status · schema · datamap]
      SVC[services/agent.py<br/>3-stage pipeline]
      GRD[guardrails<br/>SQL guard + rule engine]
    end
    LLM[Together AI<br/>GLM]
    PG[(Neon Postgres<br/>data + pgvector)]
    RD[(Upstash Redis<br/>jobs · memory · limits · config)]
    P -- POST /api/query/start --> API
    P -- GET /api/query/status/id --> API
    API --> SVC --> GRD --> PG
    SVC <--> LLM
    SVC <--> RD
```

Clean layers: `domain/` (data classes, interfaces), `services/` (the pipeline), `infrastructure/` (Postgres,
Redis, LLM, embeddings) and `api/` (routes), wired together in `app/container.py`.

## The demo data

A generated hospital: **19 tables**, 1,200 patients, 100 doctors and about 53,000 rows of appointments,
admissions, prescriptions, lab results, invoices and insurance claims. No real person is in it. Ask
"What kind of questions can I ask you?" and it tells you what it holds.

## Answers built from blocks

The model labels every piece of its answer with a type, and the page lays out each type its own way:

| Tag | Shown as |
|---|---|
| `<text>` | short paragraphs that wrap |
| `<stats>` | the key figures, as small cards that wrap (`Label: value`, one per line) |
| `<list>`, `<list ordered>` | bullet points, or a ranking or steps |
| `<table>` | a comparison that scrolls sideways inside its own box |
| `<note>` | a caveat, such as missing data or an assumption |

An answer can use any number of each, in any order. The app adds one SQL block per query it actually ran,
so the SQL shown is always the real one. Tags stream well, so each block appears while the model is still
writing it; [`answer_blocks.py`](app/services/parsing/answer_blocks.py) reads them, checks each block with
Pydantic and turns anything malformed into plain text. The page builds every block as elements, never as
raw HTML from the model.

Because wide content scrolls inside its own block, an answer card is never wider than the screen: on a
phone the page only scrolls up and down, with no zooming, and on a laptop the page widens so tables have
room.

## A start page that changes

The heading, the example questions and the loader lines live in the `landing` block of the runtime config,
so Redis can change them without a redeploy. Every visit gets a random heading, the pinned question plus a
random mix of the rest, and a different loader line, so the page never feels static.

Later, an LLM will write these from the data itself, so the start page keeps up with what the hospital
records show.

## One persona, every step

Vaidya's name, voice and limits live in one `persona` block of the runtime config. The same block is loaded
into the guardrail step and the analyst, so a question turned away at the first step still gets a friendly
reply that says what Vaidya can answer.

## Measured, not guessed

| Eval | What it checks | Where |
|---|---|---|
| Agent eval | latency p50/p95 per stage, tokens, cost, accuracy against reference SQL | `benchmarks/run_agent_eval.py` |
| Retrieval eval | recall@k, precision@k, F1@k, hit@k, MRR of the knowledge base | `benchmarks/run_retrieval_eval.py` |
| Guardrail eval | prompt injection, data changes, off-topic questions | `benchmarks/run_guardrail_eval.py` |

How to run each one is in [`SETUP.md`](SETUP.md#measure-it).

## Limits

5 questions a minute and 20 a day per visitor, 80 a day for the whole site, at most 50 rows shown per
answer, and queries stop after 5 seconds. These keep a public demo's bill small, and they can all be changed
in `config/`.

## Project layout

```text
app/            FastAPI app: api/, core/, domain/, services/, infrastructure/, container.py
config/         prompts, examples and limits per dataset (overridable in Redis)
data/           column descriptions and schema rules per dataset
prompts/        system prompts for the three stages
public/         the chat page
benchmarks/     question sets, evals and their latest results
scripts/        seed the data, push config to Redis, build the index
tests/          unit, route and regression tests (pytest)
```
