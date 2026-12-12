# Data-Whisperer: project overview

Data-Whisperer is a chatbot that answers questions about a PostgreSQL database in plain English. You type a
question such as "Which doctor had the most completed appointments last month?" and it returns the answer as
a table, together with the SQL query that produced it. It was built by Aditya Raj Pandey as an end-to-end
example of a safe, low-cost text-to-SQL system on an open-weight model.

## What it can do

- Answer data questions: lists, counts, totals, rankings, trends over time and comparisons, across joins of
  several tables.
- Hold a short conversation: when you ask what it can do, ask something too broad, or ask for advice, it
  replies in plain text, suggests specific questions and offers follow-ups instead of guessing a query.
- Suggest two or three follow-up questions after every answer, which you can click to ask.
- Explain itself: questions about how the app works are answered from this knowledge base (RAG).

## What it will not do

- Change data. Requests to delete, update or insert are refused, and the server blocks any statement that
  is not a single read-only SELECT, whatever the model writes.
- Answer what the data does not hold, such as opinions or the weather; it says the question is unanswerable.
- Make decisions for you. For "which department should we invest in?" it suggests the queries that would
  inform the decision.

## Datasets

The deployed app answers questions about a mock hospital: 19 tables, 1,200 patients, 100 doctors and about
53,000 rows, all generated, so no real person is in it. A smaller demo store (customers, products, orders)
ships with the repo as well. Switching datasets is configuration only: a schema name, a column-description
file and a prompt file.

## Tech stack

- Backend: Python, FastAPI, SQLAlchemy (async) and asyncpg, deployed as a Vercel serverless function.
- Model: an open-weight LLM behind any OpenAI-compatible API (Together AI in production; Groq, vLLM,
  llama.cpp or Ollama also work by changing two settings).
- Database: Postgres on Neon, with pgvector for the knowledge-base embeddings (all-MiniLM-L6-v2, run
  locally with fastembed).
- Redis (Upstash): answer cache, live prompt configuration and rate limits.
- SQL safety: sqlglot parses every generated query before it runs.
- Frontend: a single static HTML page served by Vercel's CDN.
