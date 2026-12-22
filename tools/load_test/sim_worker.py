"""The real worker with a simulated model, so a load test costs nothing.

Everything else is production code: the queue, the OCR, the engine, and the shared limit of
requests per minute, which the simulated model obeys and records.
"""

import asyncio
import os
import time
from typing import Any

from redis.asyncio import Redis

from agents.assumptions.schemas import DriverReview
from agents.ingestion.schemas import (
    CanonicalKey,
    DocumentClassification,
    DocumentType,
    ExtractedFact,
    ExtractionResult,
    FactKind,
    PageCategory,
    PageLabel,
    PageTriage,
    Statement,
)
from agents.llm import LLMError, LLMResult, LLMUsage
from assiduous_api import worker
from assiduous_api.core.config import Settings, get_settings
from assiduous_api.services.dispatcher import Dispatcher
from assiduous_api.services.llm_limit import SharedRateLimiter
from docproc import Scale

SENT = "loadtest:sent"  # when each request left, for the report
LATENCY_S = float(os.environ.get("SIM_LATENCY_S", "2"))
LEASE_S = float(os.environ.get("SIM_LEASE_S", "90"))


def _fact(key: CanonicalKey, label: str, value: str) -> ExtractedFact:
    return ExtractedFact(
        kind=FactKind.LINE_ITEM,
        statement=Statement.INCOME_STATEMENT,
        canonical_key=key,
        label=label,
        period_end="2026-06-30",
        period_months=12,
        value=value,
        unit="EUR",
        scale=Scale.UNITS,
        page_number=1,
        quote=f"{label} {value}",
        text=None,
    )


ANSWERS: dict[type, Any] = {
    DocumentClassification: DocumentClassification(
        # Not financial statements, so the plan's figures stay those of the seeded report.
        document_type=DocumentType.OTHER,
        company_name="Senus PLC",
        is_relevant=True,
        relevance_reason="Simulated",
        financial_period_end="2026-06-30",
        period_months=12,
        currency="EUR",
        scale=Scale.UNITS,
        audited=False,
        contains_financial_statements=True,
        summary="Simulated.",
    ),
    PageTriage: PageTriage(
        pages=[
            PageLabel(
                page_number=1, categories=[PageCategory.INCOME_STATEMENT], parent_company_only=False
            )
        ]
    ),
    ExtractionResult: ExtractionResult(
        facts=[_fact(CanonicalKey.REVENUE, "Turnover", "998002")],
    ),
    DriverReview: DriverReview(proposals=[], risks=[]),
}


class SimulatedLLM:
    def __init__(self, redis: Redis, limiter: SharedRateLimiter) -> None:
        self._redis = redis
        self._limiter = limiter

    async def parse(self, *, model: str, output_type: type, **_: Any) -> LLMResult[Any]:
        await self._limiter.acquire()
        await self._redis.zadd(SENT, {f"{os.getpid()}:{time.time_ns()}": time.time()})
        await asyncio.sleep(LATENCY_S)
        if output_type not in ANSWERS:  # optional texts: the stages stand without them
            msg = "Not simulated"
            raise LLMError(msg)
        return LLMResult(ANSWERS[output_type], LLMUsage(model, 1, 1))


def _simulated(settings: Settings, redis: Redis | None = None) -> SimulatedLLM:
    assert redis is not None  # noqa: S101
    return SimulatedLLM(redis, SharedRateLimiter(redis, "simulated", settings.gemini_rpm))


class _ShortLease(Dispatcher):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs, lease_s=LEASE_S)


worker.build_llm = _simulated  # type: ignore[assignment]
worker.Dispatcher = _ShortLease  # type: ignore[misc]


# arq reads only the class itself, not what it inherits, so this is the real one.
WorkerSettings = worker.WorkerSettings

assert get_settings().environment != "production"  # noqa: S101
