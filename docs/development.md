# Development

## Running it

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
  way to tell which addresses have accounts (see [Accounts and sign-up](accounts.md)).
- Multi-tenant: every company belongs to an organisation and every query is scoped to the
  caller's; ids of other organisations answer 404.
- Request limits per person and per login attempt, shared by every API process
  (see [Several people at once](multi-user.md)).
- Security headers on API and web, strict CORS, request IDs in structured logs.
- Containers run as non-root; ports bind to localhost in Compose.
- Uploads are modelled with opaque storage keys and SHA-256 deduplication.
