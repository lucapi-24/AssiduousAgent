# Several people at once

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
[ADR 5](adr/0005-fair-queue-in-postgres.md).

**The web app polls, lightly.** An open plan asks for its state (a few hundred bytes) every
2.5 s while agents work and every 15 s otherwise, loads the plan again only when its version
changed, asks only for new events, and stops while the tab is hidden. It needs no open connection
per person, so any API process can answer any request.

## Scaling out

| Add | When | How |
| --- | --- | --- |
| Workers | People wait in the queue | `docker compose up --scale worker=3`, or the same image on more machines. No other change |
| API processes | Requests get slow | More copies behind the proxy; sessions are signed tokens and limits live in Redis |
| Postgres connections | Processes × (`DB_POOL_SIZE` + `DB_MAX_OVERFLOW`) nears 100 | Smaller pools or PgBouncer |
| Gemini quota | Jobs run but wait for the model | A higher tier and `GEMINI_RPM`; more workers do not help |

One thing must change before using several machines: uploads are on a local disk
(`LocalStorage`), so they need object storage or a shared disk. `Storage` is the interface to
implement.

## Load test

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
