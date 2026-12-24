# 3. Agent design

- Status: accepted (ingestion, historicals, assumptions and forecast implemented; later stages follow this design)
- Date: 2026-12-10

## Context

The brief asks us to "design the agent architecture deliberately": show how agents are
orchestrated, which tools they call, how outputs are checked and where a person approves before
the next stage runs. A CFO must be able to follow the agents live and override any output.

The test documents show what "any PDF" really means:

| Company | Document | Pages | Text layer |
| --- | --- | --- | --- |
| Senus PLC | Annual Report and CFS FY2026 | 31 | **None (scanned images)** |
| Senus PLC | Half-year results Dec 2025 | 9 | Yes |
| Senus PLC | AGM statement Jul 2026 | 3 | Yes |
| BLK Global | Preliminary results FY2026 | 46 | Yes |
| BLK Global | Information Document Jul 2026 (listing) | 93 (16 MB) | Yes |
| BLK Global | AGM statement Nov 2026 | 4 | Yes |
| BLK Global | Issue of equity Sep 2026 | 3 | Yes |

Pages 58-93 of the BLK Information Document (the audited FY2024 and FY2025 accounts) are
scanned too. So ingestion must handle scanned PDFs, long documents and documents with little or no
financial data. Senus FY2024 figures are not in these files: the system must report missing
periods instead of inventing them.

## Decision

### 1. Orchestration: a deterministic state machine, not a planner agent

The pipeline order is fixed by the brief, so code owns it. A `PlanRun` moves through
`ingestion → historicals → assumptions → forecast → scenarios → report`. Each stage runs in the
worker as a `StageRun`, writes `AgentEvent`s as it goes (streamed to the UI over SSE), runs its
checks and stops in `awaiting_review`. Only a human approval moves the run on. An override
re-opens the stage and marks every later stage stale.

Inside a stage we use the simplest thing that works:

- **Single LLM calls with structured outputs** for well-defined steps (classify, extract).
- **A tool-using agent loop** only where the model must explore (deriving assumptions across
  many documents and facts).

We call the Claude Messages API directly and own the loop (no agent framework, no hosted agent
runtime). The loop must pause for humans, write to our database and log every step for audit.

### 2. LLMs read and explain, code calculates and verifies

| Done by the LLM | Done by code |
| --- | --- |
| Classify a document and judge relevance | Validate files, hash, split pages, extract text layer and tables, OCR |
| Find which pages hold statements and KPIs | Normalise units and scale (k, m), signs and periods |
| Extract line items and narrative facts with page and quote | Check the quote and number exist on the cited page |
| Propose drivers with rationale and citations | Build the 3 statements, forecast and scenarios (`fin_engine`) |
| Write the board report narrative | Integrity checks, Excel and PowerPoint rendering |

### 3. Stage tools and permissions

Agents never get network access or direct database writes. Every tool is a typed function
with a JSON schema (`strict: true`) and validates its input again before running.

- Ingestion: no tools (single calls over page content).
- Assumptions: `search_facts`, `read_page`, `get_historicals`, `propose_assumption`
  (writes a *proposal*, rejected without a citation).
- Historicals / forecast / scenarios: the agent only calls `fin_engine` functions and explains
  results; it cannot write numbers into statements.
- Report: `get_model_summary`, `get_scenarios`; the deck is rendered by code from its text.

### 4. Validation gates (automatic, before human review)

- Every extracted number appears on its cited page (text layer or OCR text). Old 1-bit scans
  make Tesseract misread digits (e.g. Senus `178,355` read as `178,365`), so scanned pages are
  OCR'd (one pass for every page, two more for the pages figures are extracted from) and
  also shown to the model as images. A number no pass confirms is
  marked `needs_review_scan`, not rejected; the arithmetic checks below then decide.
- Tables are copied, not split into facts: the model returns each statement as columns
  (headings once) and rows (label and values in column order), and code dates every value
  from its column, checking the model's column date against the year printed in the heading.
  A value can no longer land in the wrong year on its own (Gemini once dated "cash at
  beginning of year" at the start of the year).
- Every table cell is checked by position, without an LLM: the row is found by its label and
  the value columns by their headings, from the word boxes of the text layer (pdfplumber) or
  of the OCR (Tesseract). Same number in the same column → `verified_table`; the number is in
  another column of that row → `wrong_column` (not used by the model, shown for review).
- Statement subtotals add up; balance sheet balances; cash reconciles.
- Extraction quality is measured, not judged by eye: hand-verified gold sets
  (`packages/agents/tests/fixtures/gold/`, Senus FY2026 scan and BLK FY2026 text PDF) and
  `python -m agents.ingestion.evaluate gold.json report.json` give accuracy per value, telling
  wrong numbers from right numbers in the wrong period and from missing rows.
- The same figure agrees across documents (e.g. FY2025 in the annual report vs the comparative
  in the half-year); conflicts are surfaced with both sources.
- Every assumption cites at least one document, page and quote.
- Required periods are present; gaps are listed, not filled silently.

A failed check is fed back to the model once with the error; if it still fails, the stage stops
and shows the failure for review.

### 5. Models, providers and cost

- The provider is configuration (`LLM_PROVIDER`): **Gemini** by default (`gemini-3.8-flash`,
  free tier of Google AI Studio) or **Claude** (`claude-haiku-5-5` for classification and triage,
  `claude-opus-5-5` for extraction). Both read page images and return schema-constrained JSON.
- Local models (Ollama) and other free APIs were considered and rejected for now: local vision
  models need a ~8-24 GB GPU; Groq lists no vision model and caps tokens per minute at a level
  below one triage call; OpenRouter free models allow 50 requests a day without credits.
- Only relevant pages are sent, free-tier 429s are retried with backoff, and token usage is
  recorded per document.

### 6. Security

- Uploaded documents are untrusted. Their text is passed as data, never as instructions; the
  ingestion stage has no tools to misuse; outputs are schema-validated.
- Upload limits: PDF magic bytes, size and page caps, SHA-256 dedup, opaque storage keys.
  Parsing runs in the worker, not the API process.
- The API key lives only in the worker's environment.

### 7. Evaluation

A small golden set per company (e.g. revenue, EBITDA, cash, net assets per year with their pages)
checked in CI with recorded model responses, and run live on demand to compare prompts/models.

### 8. Historicals before assumptions

The brief lists drivers before historicals, but drivers are ratios of the historical statements
(growth, margins, working-capital days), so the historicals stage runs first. An override of a
historical line then marks the drivers stale, as an override of any stage does for later ones.

## Consequences

The design is predictable, auditable and cheap to test, at the cost of less autonomy than a
planner agent. Adding a stage means adding a state and its checks, not re-prompting a planner.

## Implementation notes (ingestion)

- `packages/docproc`: validation, per-page text and tables (pdfplumber, layout mode), OCR
  fallback (Tesseract, pages in parallel; extra passes only on extracted pages), amount matching (`1,234`, `(1,234)`, `€837k`, `20.7m`).
- `packages/agents/ingestion`: classify and triage with `claude-haiku-5-5`, extract with
  `claude-opus-5-5` in batches of 2 pages; verification, statement ties and cross-document
  reconciliation in plain code.
- `apps/api`: upload (validated, deduplicated, stored under opaque keys) → arq job →
  `document_pages`, `extracted_facts`, `agent_events`. Discarded documents can be restored with
  `POST /documents/{id}/reprocess {"force_relevant": true}`.
- Measured locally: the 93-page BLK document takes ~3 minutes of OCR (36 scanned pages);
  text-layer documents take seconds.

## Implementation notes (historicals and assumptions)

- Historicals use no LLM. `fin_engine.historicals` maps facts to model lines and solves the
  accounting identities in a fixed order: a missing part is derived, a missing subtotal is
  computed, a reported total that its extracted parts do not reach gets a visible plug line
  with a warning, and identities without a plug (balance sheet, cash) are checks. Duplicate
  figures under one key are resolved by the identity they must satisfy.
- Assumptions use **one structured call** instead of the tool loop of section 3: a company's
  narrative evidence is tens of facts and fits in one prompt, so `search_facts` and `read_page`
  would only add latency on a rate-limited free tier. The model sees the baseline drivers, KPIs
  and evidence under short ids (`F12`; models copy those reliably, UUIDs not), and code
  validates every cited id. The tool loop remains the option if the evidence outgrows a prompt.

## Implementation notes (forecast)

- The forecast is code only (`fin_engine.forecast`): drivers in, integrated statements out.
  The first forecast year is built monthly (the budget) and aggregated, so the budget and the
  plan are one model. A funding facility absorbs shortfalls instead of negative cash; its peak
  and first draw are the funding need and runway that the scenarios stage will compare.
- People change the forecast through inputs, not numbers: an override names an input, a year
  (or all years) and a reason, and the stage re-runs. Overrides carry a scenario column so the
  scenarios stage can store its adjustments in the same table.
- The model only explains. Its commentary refers to figures by id and code inserts them, which
  makes "every number in the narrative comes from the model" checkable rather than hoped for;
  the same pattern is intended for the board report.

## Implementation notes (scenarios)

- A scenario is not a separate model: it is the base inputs plus stated adjustments plus a
  person's overrides for that case, run through the same engine. Differences between cases
  can therefore only come from inputs a reviewer can see, and every case passes the same
  checks. The base case is rebuilt from the forecast's inputs, so it cannot drift from the
  approved forecast.
- The default sensitivities are a policy (symmetric moves on growth, margin, cost growth and
  collection), not a model's guess. Having the model propose company-specific cases from the
  documents' risk sections was considered; it is left for when risks are extracted as cited
  facts, so that an adjustment can cite its source like a driver does.
- Funding is an input, not a fixed mechanism: `equity_funding_share` splits each shortfall
  between new equity and debt, per year and per case. Equity is the default for loss-making
  companies; debt keeps the interest cost and shows the effect on equity.
- The model compares the cases under the same metric-id rule as the forecast commentary.

## Implementation notes (board report)

- The report is built from the approved stage outputs as stored, not by re-running the
  engine, so it cannot show a figure that differs from what was reviewed. A change upstream
  marks it stale like any later stage.
- The deck is data first (`Deck`: slides with tiles, tables, charts and points) and a file
  second. The stage stores the data for review; the API draws the `.pptx` on download. This
  keeps binary files out of the database and the worker stateless, lets a person edit the
  words before any file exists, and lets the visual style change without touching content.
- The model writes words only, under the metric-id rule; each section falls back to sentences
  written by code, so a missing API key or a bad answer degrades the prose, not the report.
- The slides follow the brief's wording (key assumptions, risks, differences between
  scenarios). Why an assumption has its value comes from the plan itself (its origin: actuals,
  target ramp, policy, judgement or override), not from the model. Risks the documents record
  are given to the model with ids (R1...) and code appends their page, so a risk on the slide
  is cited the same way as an assumption.
- People edit the narrative, not the numbers. Numbers change through overrides in the stage
  that owns them, which keeps one source of truth and an audit trail per figure.

## What changed from this design

- **No stage uses a tool loop.** Section 3 planned one for the assumptions; one structured call was
  enough. The model never chooses a tool: code runs them around each call.
- **Progress is polled, not streamed over SSE** (section 1). See [ADR 5](0005-fair-queue-in-postgres.md).
- **Failed checks go to the person, not back to the model** (section 4). Only invalid driver
  proposals and commentary are sent back once.
