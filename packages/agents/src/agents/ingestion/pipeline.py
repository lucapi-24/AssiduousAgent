"""Ingestion of one document: pages → classify → triage → extract → verify.

Pure orchestration: no database, no HTTP. Progress is reported through ``on_event`` so the
worker can persist and stream it.
"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from agents.ingestion import steps
from agents.ingestion.config import IngestionConfig
from agents.ingestion.schemas import DocumentClassification, PageTriage
from agents.ingestion.verify import VerifiedFact, statement_checks, verify_facts
from agents.llm import LLMUsage, StructuredLLM
from docproc import PageContent, extract_pages
from docproc.numbers import SCALE_FACTOR
from fin_engine import CheckResult

EventSink = Callable[[str, dict[str, Any]], Awaitable[None]]


async def _ignore(_type: str, _payload: dict[str, Any]) -> None:
    return None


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
) -> IngestionResult:
    """Run ingestion. ``force_relevant`` keeps going when a person overrode a discard."""
    config = config or IngestionConfig()

    # PDF parsing and OCR are CPU-bound: keep them off the event loop.
    pages = await asyncio.to_thread(extract_pages, pdf)
    scanned = sum(p.ocr_used for p in pages)
    await on_event("pages_extracted", {"pages": len(pages), "ocr_pages": scanned})

    classified = await steps.classify(llm, pages, config)
    result = IngestionResult(
        pages=pages, classification=classified.output, usage=[classified.usage]
    )
    await on_event("classified", classified.output.model_dump(mode="json"))
    if result.discarded and not force_relevant:
        await on_event("discarded", {"reason": classified.output.relevance_reason})
        return result

    triaged = await steps.triage(llm, pages, config)
    result.triage = triaged.output
    result.usage.append(triaged.usage)
    selected = steps.pages_to_extract(triaged.output)
    await on_event("pages_selected", {"pages": selected})

    facts, usage = await steps.extract(llm, pdf, pages, selected, config)
    result.usage.extend(usage)
    result.facts = verify_facts(facts, pages)
    verified = sum(f.is_verified for f in result.facts)
    await on_event("facts_extracted", {"facts": len(result.facts), "verified": verified})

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
