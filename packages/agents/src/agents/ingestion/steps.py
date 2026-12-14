"""The three LLM steps of ingestion: classify, triage, extract."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Sequence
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
from agents.llm import ContentPart, ImagePart, LLMResult, LLMUsage, StructuredLLM, TextPart
from docproc import PageContent, render_page_png

logger = logging.getLogger(__name__)
BatchSink = Callable[[dict[str, Any]], Awaitable[None]]


async def _no_batch_sink(_payload: dict[str, Any]) -> None:
    return None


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
    on_batch: BatchSink = _no_batch_sink,
) -> tuple[list[ExtractedFact], list[LLMUsage]]:
    by_number = {p.page_number: p for p in pages}
    batches = [
        list(page_numbers[i : i + config.pages_per_batch])
        for i in range(0, len(page_numbers), config.pages_per_batch)
    ]
    semaphore = asyncio.Semaphore(config.max_concurrency)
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
            )
        done += 1
        await on_batch(
            {
                "batch": f"{done}/{len(batches)}",
                "pages": batch,
                "facts": len(result.output.facts),
                "seconds": round(time.monotonic() - started, 1),
                "output_tokens": result.usage.output_tokens,
                "thinking_tokens": result.usage.thinking_tokens,
            }
        )
        return result

    results = await asyncio.gather(*(run(i, b) for i, b in enumerate(batches)))
    extracted = [fact for r in results for fact in r.output.facts]
    # A figure without a value (blank or "-" cell) carries nothing to verify or model.
    facts = [f for f in extracted if f.kind is FactKind.NARRATIVE or f.value is not None]
    if dropped := len(extracted) - len(facts):
        logger.info("Dropped %d facts with no value (blank or '-' cells)", dropped)
    return facts, [r.usage for r in results]
