# 1. Monorepo and technology stack

- Status: accepted
- Date: 2026-12-10

## Context

The system needs a web UI for a CFO, an API, long-running AI agents and a financial engine
whose numbers must be exact and auditable. It should be easy to run locally, review and deploy.

## Decision

- One repository with `apps/` (deployables) and `packages/` (libraries).
- Backend in Python 3.12+: FastAPI, Pydantic v2, SQLAlchemy 2 (async) and Alembic on PostgreSQL.
  Python has the strongest ecosystem for LLM SDKs, document parsing and Excel/PowerPoint export.
- Background jobs with arq on Redis, so agent stages never block HTTP requests and can scale out
  by adding workers.
- Frontend in Next.js with TypeScript and Tailwind.
- Tooling: uv workspace, pnpm workspace, ruff, mypy (strict), pytest, ESLint, Vitest, pre-commit.
- Docker Compose for local development; GitHub Actions for CI.

## Consequences

Two languages to maintain, offset by using each where it is strongest. A shared contract between
backend and frontend will be generated from the FastAPI OpenAPI schema when the API grows.
