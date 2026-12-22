# 5. A fair queue in Postgres, with Redis as the doorbell

- Status: proposed
- Date: 2026-12-22

## Context

Reading a document takes minutes and most of a small machine's memory, so when several people
work at once somebody has to wait. The first version queued jobs in Redis with arq: first come,
first served, at most four at a time. That had four problems with more than one user:

- One organisation uploading twenty documents made everybody else wait for all of them.
- A job lived in Redis and its document in Postgres. If the worker was killed, or Redis was down
  at the wrong moment, the document stayed "processing" for ever and could not be retried.
- Nobody could see that they were waiting, or for how long.
- The limit of model requests per minute was counted per worker, so a second worker doubled it.

## Decision

- Jobs are rows in Postgres, saved in the transaction that creates the work.
- Workers claim them by turns: fewest jobs running plus own place in line, then least recently
  served. The same query tells people how many jobs go before theirs.
- A claim is a lease that the worker renews. When it runs out the job goes back, twice at most.
  The result and the end of the job are one transaction, refused if the lease was lost.
- arq stays as the host of the worker process (signals, heartbeat) and Redis as the doorbell,
  plus the counters that processes share: model requests per minute and requests per person.
- Plans have a version. Changes lock the plan, and are refused when made on an older version.

## Alternatives

- **Keep arq's queue with a cap per organisation.** Simple, but a cap leaves workers idle when
  only one organisation has work, and does not solve lost jobs.
- **A queue per organisation in Redis.** Fair, but still two sources of truth.
- **Celery, or a cloud queue.** More to run; fairness between tenants would still be ours to write.
- **WebSockets for progress.** Quicker by a second or two, but each open page holds a connection
  on one API process. Light polling is enough for work that takes minutes.

## Consequences

- Adding a worker, here or on another machine, is all it takes to do more at once.
- Claims go one at a time (an advisory lock). At a few milliseconds each and jobs of seconds to
  minutes, this is far from being the limit; past hundreds of workers it would need sharding.
- Jobs are kept after they finish, which gives waiting times for free but needs a clean-up some day.
