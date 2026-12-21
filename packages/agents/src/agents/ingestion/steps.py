"""The three LLM steps of ingestion: classify, triage, extract."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from agents.ingestion import prompts
from agents.ingestion.config import IngestionConfig
from agents.ingestion.schemas import (
    NARRATIVE_CATEGORIES,
    NUMERIC_CATEGORIES,
    DocumentClassification,
    ExtractedFact,
    ExtractionResult,
    FactKind,
    PageLabel,
    PageTriage,
)
from agents.ingestion.tables import Cell, table_facts
from agents.llm import ContentPart, ImagePart, LLMResult, LLMUsage, StructuredLLM, TextPart
from docproc import PageContent, render_page_png

logger = logging.getLogger(__name__)
BatchSink = Callable[[dict[str, Any]], Awaitable[None]]


async def _no_batch_sink(_payload: dict[str, Any]) -> None:
    return None


@dataclass
class Extraction:
    """Extracted facts and, parallel to them, the table cell each came from (or None)."""

    facts: list[ExtractedFact] = field(default_factory=list)
    cells: list[Cell | None] = field(default_factory=list)
    usage: list[LLMUsage] = field(default_factory=list)

    def add(self, fact: ExtractedFact, cell: Cell | None) -> None:
        self.facts.append(fact)
        self.cells.append(cell)


def _page_block(page: PageContent, *, limit: int | None = None) -> str:
    source = "OCR of a scanned page" if page.ocr_used else "text layer"
    body = page.text if limit is None else page.text[:limit]
    return f"=== PAGE {page.page_number} ({source}) ===\n{body}"


async def classify(
    llm: StructuredLLM, pages: Sequence[PageContent], config: IngestionConfig
) -> LLMResult[DocumentClassification]:
    first = pages[: config.classify_pages]
    text = "\n\n".join(_page_block(p, limit=4000) for p in first)
    return await llm.parse(
        model=config.fast_model,
        system=prompts.CLASSIFY,
        content=[TextPart(f"Total pages: {len(pages)}\n\n{text}")],
        output_type=DocumentClassification,
        max_tokens=2000,
        effort="low",
    )


async def triage(
    llm: StructuredLLM, pages: Sequence[PageContent], config: IngestionConfig
) -> LLMResult[PageTriage]:
    snippets = "\n\n".join(_page_block(p, limit=config.snippet_chars) for p in pages)
    result = await llm.parse(
        model=config.fast_model,
        system=prompts.TRIAGE,
        content=[TextPart(snippets)],
        output_type=PageTriage,
        max_tokens=8000,
        effort="low",
    )
    # Keep only labels for pages that exist, once each.
    valid = {p.page_number for p in pages}
    seen: dict[int, PageLabel] = {}
    for label in result.output.pages:
        if label.page_number in valid:
            seen.setdefault(label.page_number, label)
    return LLMResult(
        PageTriage(pages=sorted(seen.values(), key=lambda x: x.page_number)), result.usage
    )


def pages_to_extract(triage_result: PageTriage) -> list[int]:
    wanted = NUMERIC_CATEGORIES | NARRATIVE_CATEGORIES
    return [
        label.page_number
        for label in triage_result.pages
        if not label.parent_company_only and wanted.intersection(label.categories)
    ]


async def extract(
    llm: StructuredLLM,
    pdf: bytes,
    pages: Sequence[PageContent],
    page_numbers: Sequence[int],
    config: IngestionConfig,
    *,
    document_period_end: date | None = None,
    on_batch: BatchSink = _no_batch_sink,
) -> Extraction:
    by_number = {p.page_number: p for p in pages}
    batches = [
        list(page_numbers[i : i + config.pages_per_batch])
        for i in range(0, len(page_numbers), config.pages_per_batch)
    ]
    semaphore = asyncio.Semaphore(config.max_concurrency)
    batch_pages = set(page_numbers)
    done = 0

    async def run(index: int, batch: list[int]) -> LLMResult[ExtractionResult]:
        nonlocal done
        content: list[ContentPart] = []
        for number in batch:
            page = by_number[number]
            content.append(TextPart(_page_block(page)))
            if page.ocr_used:
                # OCR misreads digits; the model reads the image, we verify against both.
                png = await asyncio.to_thread(
                    render_page_png, pdf, number, dpi=config.page_image_dpi
                )
                content.append(ImagePart(png))
        async with semaphore:
            logger.info("Extraction batch %d/%d: pages %s", index + 1, len(batches), batch)
            started = time.monotonic()
            result = await llm.parse(
                model=config.strong_model,
                system=prompts.EXTRACT,
                content=content,
                output_type=ExtractionResult,
                max_tokens=config.extract_max_tokens,
                effort=config.extract_effort,
                # Figures from a weaker stand-in model came out with flipped signs and
                # swapped rows: a document waits for the extraction model instead.
                allow_fallback=False,
            )
        done += 1
        await on_batch(
            {
                "batch": f"{done}/{len(batches)}",
                "pages": batch,
                "tables": len(result.output.tables),
                "rows": sum(len(t.rows) for t in result.output.tables),
                "facts": len(result.output.facts),
                "seconds": round(time.monotonic() - started, 1),
                "output_tokens": result.usage.output_tokens,
                "thinking_tokens": result.usage.thinking_tokens,
            }
        )
        return result

    results = await asyncio.gather(*(run(i, b) for i, b in enumerate(batches)))
    extraction = Extraction(usage=[r.usage for r in results])
    for r in results:
        for table in r.output.tables:
            if table.page_number not in batch_pages:
                continue  # a page the model was not shown
            for fact, cell in table_facts(table, document_period_end):
                extraction.add(fact, cell)
        loose = [f for f in r.output.facts if f.kind is FactKind.NARRATIVE or f.value is not None]
        # A figure without a value (blank or "-" cell) carries nothing to verify or model.
        if dropped := len(r.output.facts) - len(loose):
            logger.info("Dropped %d facts with no value (blank or '-' cells)", dropped)
        for fact in loose:
            extraction.add(fact, None)
    return extraction
