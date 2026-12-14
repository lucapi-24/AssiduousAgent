# syntax=docker/dockerfile:1.7
# One image for the API, the worker and migrations. Build context: repository root.
#   docker build -f apps/api/Dockerfile .                                   (Gemini)
#   docker build -f apps/api/Dockerfile --build-arg LLM_EXTRAS=anthropic .  (adds the Claude SDK)

FROM python:3.13-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv
# Bytecode is compiled at build time: the app user cannot write it at runtime and start-up is faster.
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
ARG LLM_EXTRAS=""

# Third-party dependencies first: this layer is reused until uv.lock changes.
COPY pyproject.toml uv.lock ./
COPY apps/api/pyproject.toml apps/api/pyproject.toml
COPY packages/fin_engine/pyproject.toml packages/fin_engine/pyproject.toml
COPY packages/agents/pyproject.toml packages/agents/pyproject.toml
COPY packages/docproc/pyproject.toml packages/docproc/pyproject.toml
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --package assiduous-api --no-install-workspace \
        ${LLM_EXTRAS:+--extra $LLM_EXTRAS}

# Then our own packages, installed as regular (non-editable) wheels: no source tree is shipped.
COPY apps/api apps/api
COPY packages packages
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --package assiduous-api --no-editable \
        ${LLM_EXTRAS:+--extra $LLM_EXTRAS}

FROM python:3.13-slim AS runtime
# Tesseract OCRs scanned PDF pages during ingestion (English data only).
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/* /var/cache/apt/archives/*
# /data/storage exists in the image so a new named volume inherits app's ownership (Docker
# would otherwise create the mount point as root and uploads would fail).
RUN groupadd --system app && useradd --system --gid app --home /app app \
    && mkdir -p /data/storage && chown app:app /data/storage
WORKDIR /app
# Code stays owned by root: the app user can run it but not change it.
COPY --from=builder /app/.venv /app/.venv
COPY apps/api/alembic.ini apps/api/alembic.ini
COPY apps/api/alembic apps/api/alembic
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --retries=3 --start-period=30s --start-interval=2s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/v1/health/live')"
CMD ["uvicorn", "assiduous_api.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
