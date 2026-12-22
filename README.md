# Assiduous · Agentic 5-Year Financial Plan

A full-stack web application where a CFO uploads a company's documents and a pipeline of AI
agents builds a 3-statement financial model, a 5-year forecast, scenarios and a short board
report. A person reviews and can override the output of every stage before the next one runs.

> **Status:** every stage is implemented end to end (packages, worker, API and web UI):
> document ingestion, 3-year historicals, drivers, the 5-year forecast with the monthly budget,
> the base/upside/downside scenarios, the board report (PowerPoint) and the model in Excel. Design decisions are in
> `docs/adr/0003-agent-design.md`.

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
| `tools/load_test` | Load test with real processes and a simulated model |
| `deploy` | Production stack for one VM, set-up and deploy scripts |
| `docs` | Deployment guide and Architecture Decision Records |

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
has a 180 s timeout). A shared limiter keeps each model under `GEMINI_RPM` requests per minute
(default 8) across every worker, so calls queue instead of hitting 429. When the model is out of capacity (503) retries alternate with
`gemini-3.1-flash-lite` (`--fallback-model`), and extraction runs at most three calls in
parallel. On the free tier Google may use prompts to improve its products, which is
acceptable for public filings but not for confidential documents.

Try it on a PDF without the web app:

```bash
export GEMINI_API_KEY=...        # PowerShell: $env:GEMINI_API_KEY="..."
uv run python -m agents.ingestion samples/senus/Senus-PLC-Annual-Report-and-CFS-FY2026.pdf --out senus.json
# Score it against the hand-verified gold set
uv run python -m agents.ingestion.evaluate packages/agents/tests/fixtures/gold/senus_annual_report_fy2026.json senus.json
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
   lines it uses, and big year-on-year swings are flagged. Values that cannot be a recurring
   rate are replaced, with the raw value kept as the baseline and a warning: investment above
   100% of revenue, or one that jumped, is held at the D&A level (Senus FY2026: 260%, the
   Loamin year, becomes 18%); debtor or creditor days above 120 use the prior year or 60 days.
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
| `PUT /plan-runs/{id}/archived` | Archive a plan (`{"archived": true}`) or restore it; nothing in it is deleted, and archived plans are hidden from the company's pages |
| `PUT /documents/{id}/archived` | Set a document aside or use it again; plans read only documents that are not set aside |
| `GET /plan-runs/{id}` | Latest attempt of each stage: status, output, checks, warnings, citations |
| `GET /plan-runs/{id}/stages/{stage}/events?after=` | Follow the agents live |
| `POST /plan-runs/{id}/approve` | Approve the stage under review and queue the next; failed checks need `accept_failed_checks` |
| `POST /plan-runs/{id}/historicals/overrides` | Set a line of a year with a reason; historicals re-run, later stages become `stale` |
| `GET /plan-runs/{id}/drivers` | Current drivers with citations (document, page, quote) and override history |
| `PUT /plan-runs/{id}/drivers/{key}` | Override a driver with a reason (ratios as fractions) |

Every re-run is a new attempt, so earlier outputs and overrides stay in the audit trail.

Validated on the Senus FY2026 annual report extraction (golden test): FY2025 and FY2026 tie
and balance (23/23 checks) with four small plugs shown for review (e.g. €99 of provisions).

## 5-year forecast and monthly budget (stage 4)

`fin_engine.forecast` builds an integrated P&L, balance sheet and cash flow (indirect) for five
years from the closing balance sheet of the last historical year. No LLM touches a number.

- **Inputs:** one value per year for each input: a person's override for that year (or for all
  years), else the approved driver, else a stated fallback shown as `default` for review.
  A driver with a cited management target (e.g. Senus 2030: revenue CAGR of at least 50% to
  FY2030) climbs evenly from its computed value to the target by the target's year and holds
  it after, shown as `ramp`. The assumptions agent proposes a target only when its number is
  printed in the cited evidence; code checks it, as for any driver.
  Three policies complete them, shown as `default` until someone sets them: `minimum_cash`
  (one month of operating costs), `equity_funding_share` (100%: shortfalls are funded with new
  shares; 0% funds them with debt) and `funding_interest_rate` (10%, on the debt part only).
- **Mechanics:** revenue grows at `revenue_growth`; cost of sales from `gross_margin`; cash
  operating costs (excluding D&A) grow at `opex_growth`; investment is
  `investment_to_revenue` × revenue, split between intangibles and PP&E as last year's cash
  flow did (or, when only one line was reported, as the balance sheet does); D&A is
  `da_to_fixed_assets` × opening fixed assets; receivables and payables follow debtor and
  creditor days on trailing-twelve-month revenue and costs (a trade balance above 120 days is
  not trade terms: the excess is kept flat as other receivables/payables); tax is `tax_rate` × PBT (a credit
  on losses when the historical rate is a credit); lines without a driver are held flat.
- **Funding:** cash never goes negative silently. When cash would fall below `minimum_cash` the
  shortfall is funded: `equity_funding_share` of it as new equity (a `new_equity` line in
  equity, `equity_raised` in the cash flow) and the rest from a debt facility that later
  surpluses repay, with interest on its opening balance (no circular reference). Equity is the
  default because lenders do not fund losses and debt would leave a loss-making company with
  negative equity. The peak of funding outstanding is the funding need; the month cash would
  reach zero without it ends the cash runway.
- **Monthly budget:** the first forecast year (the current fiscal year) is built month by month
  and its annual column is the sum of its months, so budget and plan cannot disagree. Revenue
  follows last year's H1/H2 split when an interim revenue figure was extracted (cited), and
  otherwise ramps through the year at the growth rate.
- **Checks** for every year and month: the balance sheet balances, cash reconciles, cash-flow
  closing cash equals balance-sheet cash, the opening balance sheet balances, and the twelve
  months add up to the first year. A property test (Hypothesis) runs random drivers through the
  engine and requires all of them to pass.
- **Commentary (agent):** one optional model call explains the forecast. The model sees the
  key figures as metric ids (`M12`) and must write every number as `{M12}`; code substitutes
  the computed value and rejects any point with a digit the model typed (fiscal years and
  month names aside), sending it back once. If the model fails, the forecast still stands.

```bash
uv run python -m agents.forecast senus.json --plan senus_plan.json --no-llm   # numbers only
uv run python -m agents.forecast senus.json --plan senus_plan.json --out forecast.json
```

| Endpoint | What it does |
| --- | --- |
| `POST /plan-runs/{id}/forecast/overrides` | Set an input for one year (`"year": "FY2028"`) or all years, with a reason; the forecast is rebuilt |
| `POST /plan-runs/{id}/stages/{stage}/rerun` | Run a stage again after it failed or went stale (e.g. a driver changed after approval) |

## Scenarios (stage 5)

`fin_engine.scenarios` builds the upside and downside cases from the base case's inputs with
the same engine, so every case ties and is checked like the base:

- **Base** is the approved forecast (same drivers, same base overrides), number for number.
- **Upside / downside** move the base inputs by stated, symmetric adjustments in every year:
  revenue growth ±10 pp, gross margin ±2 pp, operating cost growth ∓5 pp, debtor days ∓10
  (kept within each input's range). They are labelled `scenario` next to each value. A
  A driver with a management target replaces its adjustment: the upside runs at the target
  every year and the downside at the driver's computed value, without the climb. A
  person's override for that case (one year or all, with a reason) wins over the adjustment,
  e.g. funding the downside with debt (`equity_funding_share` = 0).
- **Comparison:** last-year revenue, EBITDA, margin, net income and equity; when EBITDA turns
  positive; peak funding need split into new equity and debt; when cash falls below the
  minimum and runs out; the runway. One check per case (all its statement checks pass) and a
  warning when a case contradicts its name (an upside that needs more funding than the base).
- **Commentary (agent):** one optional call compares the cases with the same metric-id rule
  as the forecast, so every figure in it is computed.

Changing the base case goes through the forecast (and makes the scenarios stale); changing a
case goes through `POST /plan-runs/{id}/scenarios/overrides` with `"scenario": "upside"` or
`"downside"`, which re-runs only the scenarios.

## Board report (stage 6)

`agents.report` turns the approved plan into a PowerPoint deck of four slides, built around
what the brief asks the report to explain (key assumptions, risks and differences between
scenarios) in fewer than five pages:

1. **Summary:** revenue and EBITDA in the last forecast year, the base-case funding need and
   the cash runway as headline figures, a revenue and EBITDA chart, and two summary points.
2. **Key assumptions:** each base-case input with its value (first and last forecast year
   when it moves), why it has that value (kept from the actuals, climbing to a management
   target, a policy default, a judgement or a change made in review) and the page of the
   document it comes from.
3. **Differences between scenarios:** the inputs each case moves, with their values in every
   case, then what each case leads to in the last forecast year (revenue, EBITDA, first year
   of positive EBITDA, funding need), next to new funding needed to date for each case.
4. **Risks and funding:** the funding ask as the slide's message, when cash runs out, the
   base and downside funding need, and up to four risks, each with the page that records it.

- **Code lays out the deck** from the approved stage outputs as stored (historicals, drivers,
  scenarios whose base case is the approved forecast), so the slides say exactly what was
  reviewed. The deck is stored as data (`agents.report.spec.Deck`); the `.pptx` is drawn from
  it on download (`GET /plan-runs/{id}/report/download`) with native, editable charts and
  tables. Colours and fonts live in one `Theme`.
- **Narrative (agent):** one optional call writes the headline and the summary, funding and
  risk points under the metric-id rule of the forecast commentary, at most 260 characters a
  point. A section the model gets wrong (after one retry) or a failed call keeps sentences
  written by code, so the deck never depends on the model.
- **Review:** a person can rewrite the headline or any section
  (`PUT /plan-runs/{id}/report/narrative`); it is saved as a new attempt marked "edited in
  review" with the author. Figures cannot be edited there: they change through the earlier
  stages, which make the report stale. Approving the report completes the plan.
- **Checks:** fewer than five slides, the approved plan's checks pass, and every driver of the
  base case cites a document.

```bash
uv run python -m agents.report senus.json --plan senus_plan.json --company "Senus PLC" \
    --out senus_board_report.pptx            # add --no-llm for code-written sentences only
```

## The model in Excel

"Export to Excel" on a plan (`GET /plan-runs/{id}/model/download`) gives a CFO the model itself,
not a print of it: about 5,800 live formulas, so changing a blue input recalculates the three
cases, their funding need and their runway in Excel. `agents.workbook` builds it from the stored
outputs of the plan; no model call is involved.

| Sheet | What it holds |
| --- | --- |
| Summary | The case selector, the three cases compared, the state of the checks, two charts |
| Assumptions | Every input per year and case: value, who or what set it, why, and document and page |
| Historicals | The reviewed statements and key metrics, with the page behind each figure |
| Forecast, Budget | Five years and twelve months of the case picked in Summary |
| Base, Upside, Downside | The live model of each case: statements, funding, runway and workings |
| Checks | Balance, cash and budget checks, the comparison with the reviewed plan, points to review |
| Sources | The quote and page of every cited fact, and the risks found in the documents |

- **Why live formulas.** A CFO will question a model by changing it. Pasted values would be
  simpler but turn the file into a report. The upside and downside are formulas on the base case
  plus their stated change, as in the app, so they follow it.
- **The spreadsheet cannot drift from the engine.** `workbook/expr.py` builds each formula
  together with its value, so before the file is sent every line of every period is compared
  with the plan as stored; one difference above a unit of currency refuses the export. The
  values are saved in the file too, so it shows numbers in Excel's protected view.
- **Tested in a real spreadsheet.** A test has LibreOffice recalculate every cell, then types new
  inputs in the file and expects what the engine gives for the same overrides.
- **Safe to open.** Text from documents and people is written as text, never as a formula.
- Until the scenarios have run the file holds the base case; while the forecast is out of date it
  cannot be exported. Changes made in Excel stay in the file: the plan changes through the app,
  where each one is recorded with its reason.

## Web app

The Next.js app is a thin backend-for-frontend over the API:

- **Session:** `/api/session` exchanges the email and password for an API token and stores it
  in an `httpOnly`, `SameSite=Strict` cookie, so page scripts never see it. `src/proxy.ts`
  sends visitors without a session to `/login`.
- **API proxy:** `/api/backend/*` forwards the browser's calls to `API_URL` with the token as
  a Bearer header. It rejects cross-origin writes and paths that try to leave `/api/v1`.
  `API_URL` is read at runtime, so one image works in every environment.
- **Pages:** companies → a company (upload PDFs, follow extraction per document, start a plan)
  → a plan: the six stages with their status, the agent activity feed (open and polled
  while a stage runs, folded to one line afterwards), the 3-year historicals (P&L, balance sheet, cash flow, KPIs, checks, plugs; click a
  line to see its source quote and override it) and the drivers (value, method, citations,
  "model judgement" flag, override with a reason and history) and the forecast (funding need
  and runway tiles, the checked commentary, the inputs per year with their origin, click to
  override one year or all, the integrated statements next to the last actual year, and the
  12-month budget) and the scenarios (the three cases side by side, their assumptions, and the
  chosen case in full with inputs that can be changed for that case only) and the board
  report (a preview of every slide, "Download PowerPoint", and the words of the slides to
  rewrite, each marked as written by the model, by code or in review). A stage is approved from the banner; failed checks have to be accepted
  explicitly; a failed or stale stage has a "Run again" button, and a stage that is next but has
  not run (approved before it existed) has "Run this stage". "Export to Excel" is at the top of
  every plan.

## Several people at once

What happens when many people use the app at the same moment, and what each part protects:

| Situation | What the app does |
| --- | --- |
| Many people browsing | The API is stateless and asynchronous: a request only reads Postgres. No agent work runs in a request |
| Many documents and plans | They wait in one queue. Each worker takes as many as its machine can hold; the web shows "Waiting: 3 jobs ahead" |
| One organisation uploads 20 files | Organisations take **turns**: its documents get one place per round, so a newcomer goes next, not 21st. With nobody else waiting it uses every worker. More than 20 waiting jobs are refused (429) |
| Two people approve or edit one plan | Changes to a plan go one at a time, and each says which `version` the person was looking at. The second gets a 409 and the refreshed plan: nobody approves figures they have not seen or overwrites a colleague unknowingly |
| A plan changes while an agent works on it | The work is cancelled, and its late result is refused instead of being shown as current |
| Double clicks, the same file uploaded twice | One plan, one document; the database enforces it |
| A worker dies (memory, a lost VM) | It stops renewing the lease on its jobs; within two minutes another worker takes them. After two deaths the job fails with an explanation |
| A deploy | The worker finishes what it has (`WORKER_DRAIN_SECONDS`) or hands it back |
| All workers call Gemini | One count of requests per minute in Redis, whichever machine they are on |
| Uploads, page previews and exports together | `API_HEAVY_CONCURRENCY` at a time per process; others wait, and after 20 s get "try again" (503) rather than using up the memory |
| One person or script sends too much | 300 requests a minute per person; 10 login attempts per account and address in 15 minutes (429 with `Retry-After`) |
| Two organisations | Every query is scoped to the caller's organisation; another one's ids answer 404 |

**The queue is a Postgres table** (`jobs`), written in the same transaction as the document or
stage it is for, so work cannot be lost between the two. Redis only wakes the workers up; if it
is down they look every 5 seconds. Why not a plain Redis queue:
[ADR 5](docs/adr/0005-fair-queue-in-postgres.md).

**The web app polls, lightly.** An open plan asks for its state (a few hundred bytes) every
2.5 s while agents work and every 15 s otherwise, loads the plan again only when its version
changed, asks only for new events, and stops while the tab is hidden. It needs no open connection
per person, so any API process can answer any request.

### Scaling out

| Add | When | How |
| --- | --- | --- |
| Workers | People wait in the queue | `docker compose up --scale worker=3`, or the same image on more machines. No other change |
| API processes | Requests get slow | More copies behind the proxy; sessions are signed tokens and limits live in Redis |
| Postgres connections | Processes × (`DB_POOL_SIZE` + `DB_MAX_OVERFLOW`) nears 100 | Smaller pools or PgBouncer |
| Gemini quota | Jobs run but wait for the model | A higher tier and `GEMINI_RPM`; more workers do not help |

One thing must change before using several machines: uploads are on a local disk
(`LocalStorage`), so they need object storage or a shared disk. `Storage` is the interface to
implement.

### Load test

`tools/load_test` starts real API and worker processes and simulates people who upload a scanned
page, start a plan, follow it, approve stages and export to Excel. Only the model is simulated
(2 s per call).

```bash
createdb assiduous_load
DATABASE_URL=postgresql+psycopg://assiduous:change-me@localhost:5432/assiduous_load \
    uv run python -m tools.load_test --people 20 --api 2 --workers 3   # also --hog 10, --kill, --rpm 30
```

Measured on a 4-core machine; no run had an error or an unfinished job:

| Run | Result |
| --- | --- |
| 20 people, 1 API and 1 worker | All done in 102 s; median wait for a document 42 s; 95% of plan and list reads under 80 ms |
| The same, 2 API and 3 workers | All done in 54 s; median wait 12 s. The 4 cores were then the limit |
| 10 people, everything on one core, 1 GB settings | All done in 111 s; reads still under 60 ms (p95); worker peak 332 MB, API 164 MB |
| 10 documents of one organisation first, then 3 people, one document at a time | The 3 people finished in 46 s, the 10 documents in 119 s |
| 1 of 2 workers killed while working | Its job was retried by the other; everybody finished |

A real annual report takes minutes, not seconds, so waits are longer in practice; the order and
the behaviour under load are what this shows. A shared-core VM is slower than one of these cores.

## Accounts and sign-up

Anyone can create an account (turn it off with `SIGNUP_ENABLED=false`); it opens a new
organisation with the person as its admin, named after them: the form does not ask for one, and
the companies to model are added inside the app. `assiduous-admin create-user` still works for
seeding.

1. **E-mail.** `POST /auth/signup/code` e-mails a 6-digit code. The answer is the same
   whether or not the address has an account; a registered address gets a "you already have
   an account" e-mail instead of a code, so the form can't be used to find out who is
   registered.
2. **Code.** `POST /auth/signup/verify` checks it and returns a signup token (15 minutes).
   The web app keeps that token in an `httpOnly` cookie limited to `/api/signup`.
3. **Password.** `POST /auth/signup/complete` checks the password policy, creates the
   organisation and the user, and signs them in. The token works once.

| Protection | Default (setting) |
| --- | --- |
| Code stored as HMAC-SHA256 keyed by a key derived from the server secret, never in clear | — |
| Code lifetime | 15 min (`SIGNUP_CODE_TTL_MINUTES`) |
| Wrong guesses before the code is void | 5 (`SIGNUP_CODE_MAX_ATTEMPTS`) |
| Wait between two codes for one address | 60 s (`SIGNUP_RESEND_COOLDOWN_SECONDS`) |
| Codes per address per hour | 5 (`SIGNUP_MAX_CODES_PER_EMAIL_PER_HOUR`) |
| Codes per client IP per hour | 20 (`SIGNUP_MAX_CODES_PER_IP_PER_HOUR`) |
| Password | 12–128 characters, not repetitive, not containing the e-mail (NIST 800-63B style) |

A newer code voids the older one; requests for one address are serialised with a Postgres
advisory lock so parallel calls can't slip past the limits. Over-limit calls get `429` with
`Retry-After`. E-mail is sent after the response, so a slow or failing provider neither delays
the answer nor shows in it (failures are logged).

**E-mail providers** (`EMAIL_BACKEND`): `console` writes the e-mail to the API log (local
only; refused in staging/production) and `smtp` works with any provider. Free options:
[Brevo](https://www.brevo.com/free-smtp-server/) (300 e-mails a day,
`smtp-relay.brevo.com:587`) or Gmail with an app password (`smtp.gmail.com:587`). Docker
Compose includes [Mailpit](https://mailpit.axllent.org/), which catches every e-mail at
http://localhost:8025.

The per-IP limit uses the client address. Behind a reverse proxy, set uvicorn's
`FORWARDED_ALLOW_IPS` to the proxy's address so `X-Forwarded-For` is trusted only from it.

## Getting started

Requirements: Python 3.12+, [uv](https://docs.astral.sh/uv/), Node 22+, pnpm 10, Docker,
and [Tesseract](https://github.com/tesseract-ocr/tesseract) for OCR when running outside Docker
(Windows: `winget install UB-Mannheim.TesseractOCR`).

```bash
cp .env.example .env

# Everything in containers
docker compose up --build        # web :3000, api :8000/docs, e-mails :8025 (Mailpit)
# Sign up at http://localhost:3000/signup (the code arrives in Mailpit), or seed a user:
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

## Deployment

Every push to `main` that passes the checks is deployed to one Linux VM over SSH: GitHub Actions
builds the images, runs the production stack on the runner as a smoke test and publishes them;
the VM pulls them, backs up the database, migrates and switches, and goes back to the previous
version if the new one is not healthy. Caddy serves HTTPS with automatic certificates.

Set-up, operation and sizing: [docs/deployment.md](docs/deployment.md). Why this way:
[ADR 4](docs/adr/0004-single-vm-continuous-deployment.md). Files: `deploy/` and
`.github/workflows/`.

## Quality

```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest                    # unit tests
uv run pytest -m integration     # needs Postgres and Redis
pnpm web:lint && pnpm web:typecheck && pnpm web:test
uv run pre-commit install        # run the checks on every commit
```

CI (`.github/workflows/ci.yml`) runs lint, strict type checks, tests with coverage, migration
up/down/drift checks and concurrency tests against a real Postgres and Redis, the frontend build, Docker image builds with a smoke
test of the production stack, secret scanning and a dependency audit. Dependabot keeps dependencies current.

## Security

- Argon2 password hashing, short-lived JWT access tokens; the app refuses to start in
  staging/production with a weak `JWT_SECRET`, or with sign-up on but no real SMTP server.
- Sign-up by e-mail code: hashed single-use codes with expiry, attempt and send limits, and no
  way to tell which addresses have accounts (see [Accounts and sign-up](#accounts-and-sign-up)).
- Multi-tenant: every company belongs to an organisation and every query is scoped to the
  caller's; ids of other organisations answer 404.
- Request limits per person and per login attempt, shared by every API process
  (see [Several people at once](#several-people-at-once)).
- Security headers on API and web, strict CORS, request IDs in structured logs.
- Containers run as non-root; ports bind to localhost in Compose.
- Uploads are modelled with opaque storage keys and SHA-256 deduplication.

## AI-assisted development workflow

To be documented as the project progresses (tools used, prompts, how outputs were verified).

## Assumptions and validation

Automatic checks: every extracted number is found on its cited page; statement subtotals tie;
the balance sheet balances; cash reconciles within the year and across years; balance sheet cash
equals cash flow closing cash; the forecast ties in every year and budget month and the budget
adds up to the first forecast year; the Excel model reproduces the plan line by line; every driver cites at least one verified fact (or, for an
override, a person's reason). Plugs, derived lines, conflicting sources and missing years are
listed for review rather than hidden.
