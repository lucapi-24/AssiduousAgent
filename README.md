# Assiduous · Agentic 5-Year Financial Plan

A web application where a CFO uploads a company's documents and AI agents build a linked
three-statement model, a five-year forecast with a monthly budget, three scenarios, a board
report in PowerPoint and a live model in Excel. A person reviews each stage before the next one
runs.

- **Live app:** https://assiduous.lucapetidier.dev
- **Demo video:** https://youtu.be/azDDLQPvpFI
- **Run it locally:** `cp .env.example .env && docker compose up --build`, then open
  http://localhost:3000/signup. Agents need a `GEMINI_API_KEY` in `.env`.
  More in [docs/development.md](docs/development.md).

## Architecture

```
Browser ─► web (Next.js) ─► API (FastAPI) ─► PostgreSQL ◄─ worker(s) ─► Gemini or Claude
                                  │         data + job queue    ▲
                                  └──────► Redis ───────────────┘
                                     wake-up calls, shared limits
```

| Path | What it is |
| --- | --- |
| `apps/web` | The user interface. Keeps the session in an `httpOnly` cookie and forwards calls to the API |
| `apps/api` | API, database models, migrations, job queue and the worker that runs the agents |
| `packages/agents` | The stages: prompts, output schemas, validation, PowerPoint and Excel |
| `packages/fin_engine` | The financial engine: statements, forecast, scenarios and checks. No AI, no dependencies |
| `packages/docproc` | PDF reading, OCR and finding numbers on a page |
| `tools/load_test`, `deploy` | Load test with real processes; production stack and deploy scripts |

**Technologies:** Python, FastAPI, SQLAlchemy, PostgreSQL, Redis, Next.js, TypeScript, Tailwind,
Tesseract, Docker, GitHub Actions and Caddy. The AI provider is a setting: Gemini by default, or
Claude.

**Data model:** an organisation has users and companies. A company has documents, with their
extracted facts, and plan runs. A plan run has one row per attempt of each stage, so earlier
outputs, overrides and approvals are kept.

## Agent design

The order of the stages is fixed by the brief, so code runs them; there is no planner agent.
Inside a stage the model is called at set points and must answer in a fixed schema. **The model
does not choose tools:** code runs the tools before and after each call. This gives up some
autonomy for a process that is predictable, testable and easy to audit.

| Stage | What the model does | Tools that code runs | Automatic checks | Where a person decides |
| --- | --- | --- | --- | --- |
| 1. Documents | Classifies the document, picks pages, copies tables and quotes | PDF text, OCR, page images | Each number is on its page and in the right column; subtotals tie | Reviews the documents, sets some aside, starts the plan |
| 2. Historicals | Nothing | Financial engine | Balance sheet balances, cash reconciles | Overrides a figure, approves |
| 3. Drivers | Proposes changes, targets and risks, with evidence | Financial engine | Every driver cites a source; proposals out of range are rejected | Overrides a driver, approves |
| 4. Forecast | Writes the commentary | Financial engine | Statements tie in every year and month; the budget adds up to year 1 | Changes an input for one year or all, approves |
| 5. Scenarios | Compares the cases in words | Financial engine | The same, for each case | Changes a case, approves |
| 6. Report | Writes the points on the slides | PowerPoint builder | Fewer than five slides; the plan's checks pass | Edits the words, approves |

- **Numbers in AI text come from the engine.** The model writes `{M12}` and code inserts the
  figure. A point with a figure typed by the model is rejected.
- **Failed checks stop the approval** until a person accepts them explicitly.
- **A change marks later stages as out of date**, so an old forecast is not shown as current.
- **Uploaded text is treated as data.** Prompts say so, and the model has no tools to misuse.

Each stage in depth: [docs/stages.md](docs/stages.md). Decisions and alternatives:
[docs/adr](docs/adr).

## Several people at once

In the interview about my previous version I was asked what happens when several people connect
at the same time. I took it as something to improve, and this version is designed for it.

| Problem | Answer |
| --- | --- |
| One organisation uploads 20 files | Organisations take turns, and people see how many jobs are ahead of theirs |
| A worker dies or a deploy interrupts it | Jobs are saved in Postgres with the work they belong to, and another worker takes over |
| Two people change the same plan | Changes go one at a time; the second person is shown the new version first |
| An agent finishes after the plan has changed | Its late result is refused |
| Too many requests, logins or AI calls | Limits are counted in Redis across all processes |
| Several heavy uploads or exports together | A few run at a time; the rest wait briefly or are asked to try again |

In a load test with 20 simulated people, going from 1 worker and 1 API process to 3 and 2 cut
the total time from 102 to 54 seconds, with no errors. **The AI model was simulated**, so this
tests the queue, not how long a real report takes. Details and more runs:
[docs/multi-user.md](docs/multi-user.md).

## Strengths and limits

| Area | What the design does well | What it does not cover |
| --- | --- | --- |
| Accuracy | Figures are checked against the page and by accounting rules | If OCR and the model misread the same digit, only the accounting rules can catch it |
| Autonomy | A fixed process is predictable and cheap to test | It cannot invent a new step for an unusual company |
| Forecast | Few inputs, each one visible and editable | Customers, prices and headcount are shown as drivers but do not move the forecast; growth rates and margins do |
| Scaling | More workers need no code change | PDFs are on a local disk. Several machines need shared storage, such as Google Cloud Storage: the next step, behind the `Storage` interface |
| Availability | Every push is tested and deployed, and goes back if it is not healthy | One VM: a few seconds of downtime per deploy, and a single point of failure. Backups are on the same disk |
| Teams | Each organisation sees only its own data | Colleagues cannot be invited from the web app; an administrator adds them from the command line |
| Live progress | Light polling lets any API process answer | Updates arrive a second or two late, not instantly |
| AI provider | Can be changed by configuration | Speed and cost depend on the provider's capacity and quotas |

## Assumptions

- **Historicals before drivers.** The brief lists them the other way round, but drivers are
  computed from the historical statements.
- **Management targets are reached gradually.** The base case climbs to a published target, such
  as Senus 2030; the upside applies it from the first year; the downside ignores it.
- **Without a target, scenarios use fixed changes:** revenue growth ±10 points, gross margin ±2,
  cost growth ∓5 and customer payment ∓10 days.
- **Cash never goes below a minimum.** The shortfall is the funding need, covered with new equity
  by default. The minimum is one month of costs. Both can be changed.
- **One-off items are not repeated every year.** Very high investment or payment days are replaced
  with a normal level, and a warning shows the original.
- **Missing data stays missing.** The Senus documents have no FY2024 accounts, so that year is
  marked incomplete.

## How the outputs were validated

- **Extraction:** two reference sets with 205 values from the Senus and BLK reports, and a command
  that scores an extraction against them. Scoring a live model is done on demand, not in CI.
- **Financial engine:** unit tests, plus tests that run random inputs and require every statement
  to balance.
- **Excel:** LibreOffice recalculates the file in a test, and the app refuses an export that
  differs from the saved plan.
- **Application:** tests against real Postgres and Redis for sign-up, the plan flow, two people
  acting at once and workers that die.
- **Every push:** lint, strict types, tests, migrations, secret and dependency scans, and a trial
  deploy of the production stack.

Senus is the case used most in development. BLK has a reference set for extraction, but its full
plan has been reviewed less.

## AI-assisted development workflow

I used AI in two separate places:

| Where | Tool | What for |
| --- | --- | --- |
| Building the project | **Claude Code**, my main tool | Discussing the design, writing code and tests, finding and fixing bugs |
| Inside the app | **Gemini Flash**, Google's model | The agent: reads the documents, proposes drivers and writes the commentary |

**Decisions were never left entirely to the AI.** Claude proposed options and explained their
trade-offs; I questioned them and made the final choices.

- **Architecture.** We discussed the design before building it and came back to it as the project
  grew. The main decisions and their alternatives are in [docs/adr](docs/adr).
- **Checks.** Claude suggested how to test the outputs, adding to the checks in the brief. For
  example, the Excel model is compared with the saved plan, line by line, before each export.
- **Finance and technical questions.** Claude explained terms and answered my doubts about
  corporate finance and the technology, so I could judge each proposal.
- **Improving through use.** I ran real reports through the app, reported what looked wrong, and
  we fixed it step by step. For example:
  - One forecast asked for about €48m, largely because it repeated a one-off acquisition every
    year. One-off items now have their own rule.
  - A smaller model flipped signs when extracting figures. I chose to extract only with the main
    model.

The app follows the same idea: the AI proposes, code checks and a person approves.

## More

[Stages](docs/stages.md) · [Several people](docs/multi-user.md) · [Accounts](docs/accounts.md) ·
[Development](docs/development.md) · [Deployment](docs/deployment.md) · [Decisions](docs/adr)
