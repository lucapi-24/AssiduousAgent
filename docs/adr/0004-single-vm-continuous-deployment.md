# 4. One VM, deployed from GitHub Actions

- Status: accepted
- Date: 2026-12-22

## Context

The app has to be online for a handful of reviewers at a cost of a few dollars a month. It has a
long-running worker, a database, a queue and uploaded files on disk.

## Decision

- **One Compute Engine VM with Docker Compose.** Cloud Run + Cloud SQL + Memorystore would scale
  by itself, but costs several times more at rest, and the worker needs a process that is always on.
- **Images are built and tested in CI and pulled by the VM.** Building there would need more
  memory than running the app. Images are tagged by commit, so a version is always the same bytes.
- **CI runs the real deploy script** on the runner before publishing, so the production compose
  file, the migrations and the proxy are tested on every change.
- **SSH push instead of an agent on the VM.** Nothing extra to run, and the job's log shows the
  whole deploy. The cost is a deploy key in GitHub and port 22 open to the internet (keys only).
- **Caddy for HTTPS**: certificates are obtained and renewed with no extra process.

## Consequences

- A few seconds of downtime per deploy, and the VM is a single point of failure.
- The way out is prepared: the containers hold no state, so the database, the queue and the
  uploads can each move to a managed service through `DATABASE_URL`, `REDIS_URL` and a new
  implementation of the storage interface.
