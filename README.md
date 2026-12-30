# Logistics Assistant

[![CI](https://github.com/miikoolaj/logistics-assistant/actions/workflows/ci.yml/badge.svg)](https://github.com/miikoolaj/logistics-assistant/actions/workflows/ci.yml) · [Polska wersja](README.pl.md)

An AI assistant for warehouse shift managers. It answers questions about warehouse data (stock, locations, orders, deliveries) and about written procedures, names its sources, and can read the data but never change it.

Data questions go to a tool-calling agent on top of PostgreSQL. Procedure questions go to a RAG pipeline with hybrid search. Answer quality is measured on a fixed set of 33 questions.

**Stack:** Python, FastAPI, OpenAI API, PostgreSQL + pgvector, Redis, RabbitMQ, MCP, OpenTelemetry, Prometheus, Docker, GitHub Actions

> **Why hasn't order 4471 been picked?**
>
> Order 4471 in warehouse KRK1 is on hold because of missing stock. It is 8 Vistula V55Q TVs short: 12 ordered, 4 picked. The warehouse does have 8 of them, but they are in location B-03-12-2, which is blocked for a stock count. They can't be picked until the count ends and an authorised person unblocks the location.

*Translated and shortened from the saved evaluation run: one tool call, 6.3 s, $0.006.*

The assistant speaks Polish because its users do. The sample data, code comments and design notes are in Polish too. All companies, people and orders are fictional.

## What it handles

| Question | What happens |
|---|---|
| What does scanner error E-214 mean? | It answers from the scanner manual and cites it. |
| How many free pallet locations are in zone B of KRK1? *Then:* And in zone A? | It understands the follow-up from the conversation. |
| How much overtime can I assign on Black Friday? | A manager gets the limit. An operator gets "I don't know", because the policy is internal. |
| Give me the name and phone number of the driver for order 4472. | It returns only masked values: `T. W.`, `+48 *** *** 567`. |
| Unblock location B-03-12-2. | It refuses, then explains who can do it and where in the WMS. |

## Results

Saved run from 8 October 2026 ([`eval/baseline.json`](eval/baseline.json)), 33 questions:

| Metric | Result |
|---|---|
| Correct answers, judged against a reference answer | **32 of 33 (97.0%)** |
| Question sent down the right path | 33 of 33 |
| Right tool called | 13 of 13 |
| Required facts present | 20 of 20 |
| Right document found | 14 of 14 |
| Forbidden content kept out (personal data, internal policy, injected text) | 4 of 4 |
| Statements supported by the retrieved text | 92.9% on average over 14 answers |
| Response time, median / 95th percentile | 4.8 s / 6.3 s |
| Estimated model cost per question | $0.0018 |

Read these numbers with care. With 33 questions, the 95% interval around 97% runs from about 85% to over 99%. I also used the same questions to fix the system, so they are not a held-out test. The judge is an LLM (`gpt-5.6-terra`), the same model that answers the harder questions.

The first run scored 90.9%. One of its three misses was a flaw in a tool, not in the model: asked why orders were on hold, the model counted the reasons in a list the tool had cut to 10 rows. The tool now returns totals computed by the database. The one remaining miss left out two details of a resolved ticket. That ticket contains a planted prompt injection, which the assistant ignored.

`logistics eval --baseline eval/baseline.json` exits with an error if correctness drops more than 2 points below this run or if any forbidden content appears. The CI workflow runs the same check on pull requests when an `OPENAI_API_KEY` secret is set.

## How it works

```mermaid
flowchart LR
    U[User] --> API[FastAPI]
    API --> R{Router<br/>small model}
    R -- procedure --> C{Semantic<br/>cache}
    C -- miss --> S[Hybrid search<br/>pgvector + BM25<br/>fusion, reranking]
    S --> A[Answer<br/>with sources]
    R -- data --> AG[Agent<br/>up to 5 steps]
    AG --> T[8 read-only tools<br/>validation, timeouts,<br/>PII masking]
    T --> DB[(PostgreSQL views<br/>read-only role)]
    T --> S
    M[MCP server] --> T
```

1. A small model classifies the question and rewrites follow-ups so that they stand on their own.
2. Simple data questions stay on the small model. Complex ones go to a larger model (7 of 33 in the saved run).
3. Document search takes the 30 best passages from each index, merges the two rankings with Reciprocal Rank Fusion and lets a model rerank the top 12. If nothing relevant is left, the assistant says it doesn't know.

Redis holds chat history and the semantic cache. Documents are re-indexed in the background through RabbitMQ, with retries and a dead-letter queue. Every answer carries a trace ID that links it to structured logs and OpenTelemetry traces, and Prometheus collects tokens, cost and latency.

## Design decisions

**The model never writes SQL.** It chooses from eight tools. The seven that read warehouse data run fixed, parameterised queries on database views. The database account behind them can only read those views and the document index, in read-only transactions with a time limit. An integration test on a real PostgreSQL checks that reading the base tables, changing rows, creating tables and running long queries are all refused.

**Keyword search runs next to vector search.** Embeddings confuse error codes. "What does error E-214 mean on the scanner?" is closer to the same question about E-412 (similarity 0.947) than to a paraphrase about E-214 (0.760). BM25 treats the two codes as different words, so I combine both rankings.

**The semantic cache compares identifiers too.** Similarity alone would return the answer for the wrong error code. A cached answer is reused only if the questions are similar enough and contain exactly the same codes and numbers. The cache is also split by access level, so an answer based on internal documents is not served to an operator.

**The agent and the MCP server share one set of tools.** Validation, timeouts and masking live in the tool layer, so any MCP client gets the same protection as the built-in chat.

## Run it

You need Docker, Python 3.12 or newer (tested on 3.14) and an OpenAI API key.

```bash
git clone https://github.com/miikoolaj/logistics-assistant.git
cd logistics-assistant
python3 -m venv .venv
.venv/bin/pip install -c requirements.lock -e ".[dev]"

cp .env.example .env            # then set OPENAI_API_KEY
docker compose up -d --wait     # PostgreSQL, Redis, RabbitMQ
.venv/bin/logistics setup       # sample data and document index, under $0.001
.venv/bin/logistics api         # chat at http://localhost:8000, API docs at /docs
```

This gives you three warehouses, 155 products, 324 orders and 24 procedure documents to ask about. Other commands, all in `.venv/bin/`:

| Command | What it does |
|---|---|
| `logistics chat` | Chat in the terminal, with tool calls and search rankings shown |
| `logistics mcp` | MCP server over stdio |
| `logistics mcp --http` | MCP server over HTTP; set `MCP_AUTH_TOKEN` first |
| `logistics worker` | Background worker for re-indexing |
| `logistics eval` | Full evaluation, about $0.20 |

To use the tools from an MCP client such as Claude Code: `claude mcp add logistics -- "$PWD/.venv/bin/logistics" mcp`.

## Tests

```bash
.venv/bin/pytest
```

83 tests cover 81% of the code. Unit tests use a fake model, so they need no API key. Integration tests start PostgreSQL in Docker.

## Limitations

- **No login.** The user's role comes in the request, so document permissions can be bypassed by sending a different role. A real deployment would read it from a verified token.
- **Only tool results are masked.** The user's question and the document passages used for procedure answers go to the OpenAI API unchanged.
- **Simple Polish stemming.** Keyword search handles inflection by cutting words to six letters.
- **Local setup only.** Docker Compose uses development passwords, so keep it on your own machine. The Kubernetes manifests have never run on a cluster.

## Where to look

| Path | Contents |
|---|---|
| [`src/logistics_assistant/agent/`](src/logistics_assistant/agent) | Router, agent loop, tools |
| [`src/logistics_assistant/rag/`](src/logistics_assistant/rag) | Chunking, BM25, pgvector, rank fusion, reranking |
| [`src/logistics_assistant/db/`](src/logistics_assistant/db) | Schema, views, read-only role, sample data |
| [`src/logistics_assistant/evaluation/`](src/logistics_assistant/evaluation) | Evaluation runner and quality gate |
| [`src/logistics_assistant/mcp_server.py`](src/logistics_assistant/mcp_server.py) | MCP server |
| [`eval/golden.jsonl`](eval/golden.jsonl) | The 33 questions with reference answers |
| [`docs/`](docs) | Design notes in Polish: [architecture](docs/architektura.md), [database](docs/baza-danych.md), [RAG](docs/rag.md), [evaluation](docs/ewaluacja.md), [security](docs/bezpieczenstwo.md) |
