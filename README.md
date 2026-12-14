# Assiduous · Agentic 5-Year Financial Plan

A full-stack web application where a CFO uploads a company's documents and a pipeline of AI
agents builds a 3-statement financial model, a 5-year forecast, scenarios and a short board
report. A person reviews and can override the output of every stage before the next one runs.

> **Status:** document ingestion, 3-year historicals and drivers are implemented end to end
> (packages, worker, API and web UI). Later stages follow `docs/adr/0003-agent-design.md`.

## Architecture

```
            ┌──────────────┐   REST (BFF)   ┌──────────────┐   enqueue   ┌──────────────┐
 Browser ──►│  apps/web    │ ─────────────► │  apps/api    │ ──────────► │  worker      │
            │  Next.js     │                │  FastAPI     │   (Redis)   │  arq         │
            └──────────────┘                └──────┬───────┘             └──────┬───────┘
                                                   │                            │
                                                   ▼                            ▼
                                            ┌──────────────┐         ┌──────────────────────┐
                                            │  PostgreSQL  │◄────────│ packages/agents      │
                                            └──────────────┘         │ packages/fin_engine  │
                                                                     └──────────────────────┘
```

| Path | What it is |
| --- | --- |
| `apps/api` | FastAPI app, SQLAlchemy models, Alembic migrations, arq worker |
| `apps/web` | Next.js (App Router, TypeScript, Tailwind) frontend |
| `packages/fin_engine` | Pure-Python deterministic financial engine (statements, checks) |
| `packages/docproc` | Deterministic PDF processing: validation, text/tables, OCR, amount matching |
| `packages/agents` | Stage contracts, LLM boundary and the ingestion stage |
| `docs/adr` | Architecture Decision Records |

Key principles (see `docs/adr/`):

1. **LLMs extract and explain; code calculates.** Every number in the model comes from
   `fin_engine`, which is deterministic and unit-tested.
2. **Fixed pipeline with human gates.** Ingestion → historicals → assumptions → forecast →
   scenarios → report. Each stage produces a reviewable output and stops for approval.
3. **Everything is traceable.** Each assumption cites a document, page and quote; each override
   is stored with who, when and why; each agent step is logged as an event.
4. **Long work runs in the background.** Agents run in the worker, never in the request cycle,
   and stream progress to the UI.

## Data model

`organisations` → `users`, `companies` → `documents` → `document_pages`, `extracted_facts`;
`plan_runs` → `stage_runs`; `agent_events` (per stage run or per document); `assumptions` →
`assumption_sources` (citations) and `assumption_overrides` (audit trail).
See `apps/api/src/assiduous_api/models/`.

## Document ingestion

1. **Upload** (`POST /api/v1/companies/{id}/documents`): PDF type, size and page limits,
   SHA-256 dedup, stored under an opaque key, job queued.
2. **Pages** (code): text and tables per page; pages without a text layer are OCR'd.
3. **Classify** (fast model): document type, company, period, currency, scale and
   relevance. Irrelevant documents are discarded but can be restored.
4. **Triage** (fast model): which pages hold statements, KPIs, guidance, risks.
5. **Extract** (strong model): line items, KPIs and narrative facts with page and quote.
   Scanned pages are sent as images as well as OCR text.
6. **Verify** (code): each number must appear on its cited page, statements must tie, and
   figures are reconciled across documents (`GET /api/v1/companies/{id}/facts`).

Progress is logged as events (`GET /api/v1/documents/{id}/events?after=<id>`).

### LLM providers

The provider is configuration, not code (`LLM_PROVIDER`). Agents depend only on the
`StructuredLLM` interface.

| Provider | Models (fast / strong) | Key |
| --- | --- | --- |
| `gemini` (default) | `gemini-3.8-flash` / `gemini-3.8-flash` | `GEMINI_API_KEY`, free from Google AI Studio |
| `anthropic` | `claude-haiku-5-5` / `claude-opus-5-5` | `ANTHROPIC_API_KEY` (needs the `anthropic` extra) |

The Claude SDK is an optional extra so the default image does not carry it: build with
`LLM_EXTRAS=anthropic docker compose up --build` (or `uv sync --extra anthropic`) to use it.
Override models with `LLM_FAST_MODEL` / `LLM_STRONG_MODEL`. Free-tier quotas are per project and
return 429 when exceeded; the Gemini client backs off and retries (each retry is logged, each call
has a 180 s timeout). When the model is out of capacity (503) retries alternate with
`gemini-3.1-flash-lite` (`--fallback-model`), and extraction runs at most three calls in
parallel. On the free tier Google may use prompts to improve its products, which is
acceptable for public filings but not for confidential documents.

Try it on a PDF without the web app:

```bash
export GEMINI_API_KEY=...        # PowerShell: $env:GEMINI_API_KEY="..."
uv run python -m agents.ingestion samples/senus/Senus-PLC-Annual-Report-and-CFS-FY2026.pdf --out senus.json
```

The CLI logs every step and model call with its duration and tokens. OCR and model answers are
cached under `.cache/` by content hash, so a re-run only redoes what changed (`--no-cache` to
skip it; `--concurrency` and `--effort` to tune extraction).

## Historicals (stage 2)

No LLM. `fin_engine.historicals` builds a P&L, balance sheet and cash flow for the last three
fiscal years from the verified facts of every document:

- Each figure is mapped to a model line by statement and key; audited, more recent documents
  win, and disagreeing sources are listed.
- Accounting identities are solved in order (gross profit, operating profit, PBT, net income;
  investing, financing, net change in cash, cash reconciliation, cash on the balance sheet;
  assets, equity, the balance sheet, liabilities). A missing part is *derived* (e.g. cost of
  sales from revenue and gross profit), a missing subtotal is *computed*, and a reported total
  whose extracted parts fall short gets a visible *plug* line ("other liabilities") flagged for
  review. When a document prints two figures under one key (operating profit before and after
  exceptional items), the one that makes the identity tie is chosen.
- Identities that must hold without a plug are checks: the balance sheet balances, cash
  reconciles, balance sheet cash equals closing cash, opening cash equals last year's cash.
- Years without statements are reported, not invented: Senus has no FY2024 accounts in the
  documents, so FY2024 only carries the cash balance implied by FY2025's opening cash.
- KPIs (`fin_engine.kpis`): growth, margins, EBITDA, opex ratio, free cash flow, burn, runway,
  net cash, debtor and creditor days, revenue per customer, cost per head.
- Any line of any year can be overridden with a reason; the statements are rebuilt and
  re-checked.

## Drivers and assumptions (stage 3)

1. Baseline drivers are computed from the historicals (`fin_engine.drivers`): revenue growth,
   gross margin, opex growth, investment / revenue, D&A rate, debtor and creditor days, tax rate,
   finance costs, and customers and headcount when reported. Each cites the facts behind the
   lines it uses, and big year-on-year swings are flagged.
2. One model call reviews them against the narrative evidence (guidance, targets, one-offs,
   KPIs) and proposes changes and risks, citing evidence ids.
3. Code validates each proposal (known driver, number within bounds, cited facts exist and their
   quotes were found on the page); invalid ones are sent back once and then dropped and listed.
4. A person overrides any driver with a reason; the baseline value is kept for comparison.

```bash
uv run python -m agents.assumptions senus.json --no-llm       # historicals + baseline drivers
uv run python -m agents.assumptions senus.json --out plan.json # + model review (GEMINI_API_KEY)
```

### Plan runs (API)

| Endpoint | What it does |
| --- | --- |
| `POST /companies/{id}/plan-runs` | Start a plan from the processed documents (queues the historicals) |
| `GET /plan-runs/{id}` | Latest attempt of each stage: status, output, checks, warnings, citations |
| `GET /plan-runs/{id}/stages/{stage}/events?after=` | Follow the agents live |
| `POST /plan-runs/{id}/approve` | Approve the stage under review and queue the next; failed checks need `accept_failed_checks` |
| `POST /plan-runs/{id}/historicals/overrides` | Set a line of a year with a reason; historicals re-run, later stages become `stale` |
| `GET /plan-runs/{id}/drivers` | Current drivers with citations (document, page, quote) and override history |
| `PUT /plan-runs/{id}/drivers/{key}` | Override a driver with a reason (ratios as fractions) |

Every re-run is a new attempt, so earlier outputs and overrides stay in the audit trail.

Validated on the Senus FY2026 annual report extraction (golden test): FY2025 and FY2026 tie
and balance (23/23 checks) with four small plugs shown for review (e.g. €99 of provisions).

## Web app

The Next.js app is a thin backend-for-frontend over the API:

- **Session:** `/api/session` exchanges the email and password for an API token and stores it
  in an `httpOnly`, `SameSite=Strict` cookie, so page scripts never see it. `src/proxy.ts`
  sends visitors without a session to `/login`.
- **API proxy:** `/api/backend/*` forwards the browser's calls to `API_URL` with the token as
  a Bearer header. It rejects cross-origin writes and paths that try to leave `/api/v1`.
  `API_URL` is read at runtime, so one image works in every environment.
- **Pages:** companies → a company (upload PDFs, follow extraction per document, start a plan)
  → a plan: the six stages with their status, the agent activity feed (polled while a stage
  runs), the 3-year historicals (P&L, balance sheet, cash flow, KPIs, checks, plugs; click a
  line to see its source quote and override it) and the drivers (value, method, citations,
  "model judgement" flag, override with a reason and history). A stage is approved from the
  banner; failed checks have to be accepted explicitly.

## Getting started

Requirements: Python 3.12+, [uv](https://docs.astral.sh/uv/), Node 22+, pnpm 10, Docker,
and [Tesseract](https://github.com/tesseract-ocr/tesseract) for OCR when running outside Docker
(Windows: `winget install UB-Mannheim.TesseractOCR`).

```bash
cp .env.example .env

# Everything in containers
docker compose up --build        # web :3000, api :8000/docs
docker compose exec api assiduous-admin create-user --org "Demo" --email you@example.com --name "You"

# Or run the apps locally against containerised Postgres/Redis
docker compose up -d db redis
uv sync --all-packages
(cd apps/api && uv run alembic upgrade head)
uv run assiduous-admin create-user --org "Demo" --email you@example.com --name "You"
uv run assiduous-api             # http://localhost:8000/docs
uv run arq assiduous_api.worker.WorkerSettings
pnpm install && pnpm web:dev     # http://localhost:3000
```

### Docker images

- **API, worker and migrations share one image** (`assiduous-api:local`), built once. It is
  multi-stage: uv resolves dependencies in a builder (cached until `uv.lock` changes) and the
  runtime gets only the virtualenv with precompiled bytecode, Tesseract and the Alembic
  scripts, on `python:3.13-slim`.
- **Web** is Next.js `standalone` output on `node:22-alpine`: no pnpm, no dev dependencies,
  no source, and no `sharp` (image optimisation is off).
- Both run as a non-root user and their code is owned by root, so a compromised process cannot
  change it. Only the upload volume and the Next.js cache are writable.
- Health checks: HTTP for the API and web, `arq --check` (Redis heartbeat) for the worker; the
  web starts once the API is healthy, and services restart unless stopped.
- `.dockerignore` keeps local data (`samples/`, `.cache/`, `storage/`, `.env`) and tests out of
  the build context. CI builds both images with layer caching and reports their size.

## Quality

```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest                    # unit tests
uv run pytest -m integration     # needs Postgres
pnpm web:lint && pnpm web:typecheck && pnpm web:test
uv run pre-commit install        # run the checks on every commit
```

CI (`.github/workflows/ci.yml`) runs lint, strict type checks, tests with coverage, migration
up/down/drift checks against a real Postgres, the frontend build, Docker image builds, secret
scanning and a dependency audit. Dependabot keeps dependencies current.

## Security

- Argon2 password hashing, short-lived JWT access tokens; the app refuses to start in
  staging/production with a weak `JWT_SECRET`.
- Multi-tenant data model: every company belongs to an organisation, so all queries can be
  scoped to the caller's organisation (enforced once the auth endpoints land).
- Security headers on API and web, strict CORS, request IDs in structured logs.
- Containers run as non-root; ports bind to localhost in Compose.
- Uploads are modelled with opaque storage keys and SHA-256 deduplication.

## AI-assisted development workflow

To be documented as the project progresses (tools used, prompts, how outputs were verified).

## Assumptions and validation

Automatic checks: every extracted number is found on its cited page; statement subtotals tie;
the balance sheet balances; cash reconciles within the year and across years; balance sheet cash
equals cash flow closing cash; every driver cites at least one verified fact (or, for an
override, a person's reason). Plugs, derived lines, conflicting sources and missing years are
listed for review rather than hidden.
