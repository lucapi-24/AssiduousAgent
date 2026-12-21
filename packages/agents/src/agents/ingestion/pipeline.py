"""Ingestion of one document: pages → classify → triage → extract → verify.

Pure orchestration: no database, no HTTP. Progress is reported through ``on_event`` so the
worker can persist and stream it.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from agents.ingestion import steps
from agents.ingestion.config import IngestionConfig
from agents.ingestion.schemas import DocumentClassification, PageTriage
from agents.ingestion.verify import VerifiedFact, statement_checks, verify_facts
from agents.llm import LLMUsage, StructuredLLM
from docproc import PageContent, add_ocr_alternatives, extract_pages
from docproc.numbers import SCALE_FACTOR
from fin_engine import CheckResult

logger = logging.getLogger(__name__)

# Version of the extraction (prompts, output schema, verification). Bump it when a change makes
# documents processed earlier worth processing again; the app flags those documents.
# 2: tables dated by column and checked by position.
EXTRACTION_VERSION = "3"
EventSink = Callable[[str, dict[str, Any]], Awaitable[None]]


async def _ignore(_type: str, _payload: dict[str, Any]) -> None:
    return None


def _parse_date(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def _since(started: float) -> float:
    return round(time.monotonic() - started, 1)


@dataclass
class IngestionResult:
    pages: list[PageContent]
    classification: DocumentClassification
    triage: PageTriage | None = None
    facts: list[VerifiedFact] = field(default_factory=list)
    checks: list[CheckResult] = field(default_factory=list)
    usage: list[LLMUsage] = field(default_factory=list)

    @property
    def discarded(self) -> bool:
        return not self.classification.is_relevant and self.triage is None


async def ingest_document(
    pdf: bytes,
    llm: StructuredLLM,
    config: IngestionConfig | None = None,
    on_event: EventSink = _ignore,
    *,
    force_relevant: bool = False,
    pages: list[PageContent] | None = None,
) -> IngestionResult:
    """Run ingestion. ``force_relevant`` keeps going when a person overrode a discard.

    ``pages`` skips PDF parsing and OCR when the caller already has them (e.g. a local cache).
    """
    config = config or IngestionConfig()

    def ocr_progress(done: int, total: int) -> None:
        if done == total or done % 5 == 0:
            logger.info("OCR %d/%d", done, total)

    started = time.monotonic()
    if pages is None:
        # PDF parsing and OCR are CPU-bound: keep them off the event loop.
        pages = await asyncio.to_thread(extract_pages, pdf, on_progress=ocr_progress)
    scanned = sum(p.ocr_used for p in pages)
    await on_event(
        "pages_extracted",
        {"pages": len(pages), "ocr_pages": scanned, "seconds": _since(started)},
    )

    started = time.monotonic()
    classified = await steps.classify(llm, pages, config)
    result = IngestionResult(
        pages=pages, classification=classified.output, usage=[classified.usage]
    )
    await on_event(
        "classified", {**classified.output.model_dump(mode="json"), "seconds": _since(started)}
    )
    if result.discarded and not force_relevant:
        await on_event("discarded", {"reason": classified.output.relevance_reason})
        return result

    started = time.monotonic()
    triaged = await steps.triage(llm, pages, config)
    result.triage = triaged.output
    result.usage.append(triaged.usage)
    selected = steps.pages_to_extract(triaged.output)
    await on_event("pages_selected", {"pages": selected, "seconds": _since(started)})

    # Extra OCR passes (only used to verify figures) for the pages we extract from.
    started = time.monotonic()
    pages = await asyncio.to_thread(
        add_ocr_alternatives, pdf, pages, selected, on_progress=ocr_progress
    )
    result.pages = pages
    if any(p.ocr_used for p in pages if p.page_number in selected):
        await on_event("ocr_verified_pages", {"pages": selected, "seconds": _since(started)})

    async def batch_done(payload: dict[str, Any]) -> None:
        await on_event("extract_batch_done", payload)

    started = time.monotonic()
    period_end = classified.output.financial_period_end
    extraction = await steps.extract(
        llm,
        pdf,
        pages,
        selected,
        config,
        document_period_end=_parse_date(period_end),
        on_batch=batch_done,
    )
    result.usage.extend(extraction.usage)
    result.facts = verify_facts(extraction.facts, pages, extraction.cells)
    verified = sum(f.is_verified for f in result.facts)
    await on_event(
        "facts_extracted",
        {"facts": len(result.facts), "verified": verified, "seconds": _since(started)},
    )

    scale = classified.output.scale
    tolerance = SCALE_FACTOR[scale] if scale else Decimal(1)
    result.checks = statement_checks(result.facts, tolerance)
    await on_event(
        "checks_completed",
        {
            "passed": sum(c.passed for c in result.checks),
            "failed": sum(not c.passed for c in result.checks),
        },
    )
    return result
