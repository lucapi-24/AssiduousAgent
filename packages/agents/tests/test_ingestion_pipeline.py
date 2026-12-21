import shutil
from typing import Any

import pytest

from agents.ingestion import IngestionConfig, Verification, ingest_document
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
    StatementTable,
    TableColumn,
    TableRow,
)
from agents.llm import ImagePart
from agents.testing import FakeLLM
from docproc import PageContent, Scale

requires_tesseract = pytest.mark.skipif(
    shutil.which("tesseract") is None, reason="tesseract not installed"
)


def classification(*, relevant: bool = True) -> DocumentClassification:
    return DocumentClassification(
        document_type=DocumentType.ANNUAL_REPORT if relevant else DocumentType.OTHER,
        company_name="Senus PLC",
        is_relevant=relevant,
        relevance_reason="Audited statements" if relevant else "Menu of a restaurant",
        financial_period_end="2026-06-30",
        period_months=12,
        currency="EUR",
        scale=Scale.UNITS,
        audited=True,
        contains_financial_statements=relevant,
        summary="Annual report.",
    )


def fact(
    key: CanonicalKey, label: str, value: str | None, period: str = "2026-06-30"
) -> ExtractedFact:
    return ExtractedFact(
        kind=FactKind.LINE_ITEM,
        statement=Statement.INCOME_STATEMENT,
        canonical_key=key,
        label=label,
        period_end=period,
        period_months=12,
        value=value,
        unit="EUR",
        scale=Scale.UNITS,
        page_number=1,
        quote=f"{label} {value}",
        text=None,
    )


async def test_irrelevant_document_is_discarded_after_classification(senus_agm: bytes) -> None:
    llm = FakeLLM().queue(classification(relevant=False))
    events: list[tuple[str, dict[str, Any]]] = []

    async def sink(kind: str, payload: dict[str, Any]) -> None:
        events.append((kind, payload))

    result = await ingest_document(senus_agm, llm, on_event=sink)

    assert result.discarded
    assert [c.output_type.__name__ for c in llm.calls] == ["DocumentClassification"]
    assert [e[0] for e in events] == ["pages_extracted", "classified", "discarded"]


@requires_tesseract
async def test_scanned_statement_is_extracted_and_verified(scanned_pnl: bytes) -> None:
    triage = PageTriage(
        pages=[
            PageLabel(
                page_number=1,
                categories=[PageCategory.INCOME_STATEMENT],
                parent_company_only=False,
            )
        ]
    )
    extraction = ExtractionResult(
        facts=[
            fact(CanonicalKey.REVENUE, "Turnover", "998002"),
            fact(CanonicalKey.COST_OF_SALES, "Cost of sales", "-178355"),
            fact(CanonicalKey.GROSS_PROFIT, "Gross profit", "819647"),
            # True value from the image; the first OCR pass reads "646 450", another pass agrees.
            fact(CanonicalKey.GROSS_PROFIT, "Gross profit", "648450", period="2025-06-30"),
            fact(CanonicalKey.NET_INCOME, "Invented profit", "123456"),  # not on the page
            fact(CanonicalKey.EXCEPTIONAL_ITEMS, "Exceptional items", None),  # "-" cell
        ]
    )
    llm = FakeLLM().queue(classification(), triage, extraction)
    events: list[str] = []

    async def sink(kind: str, _payload: dict[str, Any]) -> None:
        events.append(kind)

    result = await ingest_document(scanned_pnl, llm, IngestionConfig(page_image_dpi=50), sink)

    # Extra OCR passes run only for the extracted page and are kept for verification.
    assert len(result.pages[0].ocr_alternatives) == 2
    assert events == [
        "pages_extracted",
        "classified",
        "pages_selected",
        "ocr_verified_pages",
        "extract_batch_done",
        "facts_extracted",
        "checks_completed",
    ]

    statuses = {(f.fact.label, f.fact.period_end): f.status for f in result.facts}
    assert statuses[("Turnover", "2026-06-30")] is Verification.VERIFIED_OCR
    assert statuses[("Cost of sales", "2026-06-30")] is Verification.VERIFIED_OCR
    assert statuses[("Gross profit", "2025-06-30")] is Verification.VERIFIED_OCR
    assert statuses[("Invented profit", "2026-06-30")] is Verification.NEEDS_REVIEW_SCAN
    assert ("Exceptional items", "2026-06-30") not in statuses  # empty cells are dropped

    # The scanned page is sent to the extraction model as an image as well as OCR text.
    extract_call = llm.calls[-1]
    assert any(isinstance(part, ImagePart) for part in extract_call.content)
    assert extract_call.model == IngestionConfig().strong_model
    assert not extract_call.allow_fallback  # figures come only from the extraction model

    # The arithmetic is what validates figures on a scan: 998,002 - 178,355 = 819,647.
    (gross_profit_check,) = [c for c in result.checks if c.name == "gross_profit_ties"]
    assert gross_profit_check.passed


async def test_parent_company_pages_are_not_extracted(senus_agm: bytes) -> None:
    triage = PageTriage(
        pages=[
            PageLabel(page_number=1, categories=[PageCategory.GUIDANCE], parent_company_only=False),
            PageLabel(
                page_number=2, categories=[PageCategory.BALANCE_SHEET], parent_company_only=True
            ),
            PageLabel(page_number=3, categories=[PageCategory.OTHER], parent_company_only=False),
            PageLabel(page_number=99, categories=[PageCategory.KPI], parent_company_only=False),
        ]
    )
    llm = FakeLLM().queue(classification(), triage, ExtractionResult(facts=[]))

    result = await ingest_document(senus_agm, llm)

    assert result.triage is not None
    assert [p.page_number for p in result.triage.pages] == [1, 2, 3]  # page 99 dropped
    extract_call = llm.calls[-1]
    assert len(extract_call.content) == 1
    assert "=== PAGE 1 " in extract_call.content[0].text  # type: ignore[union-attr]


async def test_given_pages_skip_pdf_parsing(senus_agm: bytes) -> None:
    llm = FakeLLM().queue(classification(relevant=False))
    cached = [PageContent(1, "Cached text of page one", [])]

    result = await ingest_document(senus_agm, llm, pages=cached)

    assert result.pages == cached
    assert "Cached text of page one" in llm.calls[0].content[0].text  # type: ignore[union-attr]


@requires_tesseract
async def test_tables_are_dated_by_column_and_checked_by_position(scanned_pnl: bytes) -> None:
    triage = PageTriage(
        pages=[
            PageLabel(
                page_number=1,
                categories=[PageCategory.INCOME_STATEMENT],
                parent_company_only=False,
            )
        ]
    )
    rows = [
        ("Turnover", CanonicalKey.REVENUE, ["998002", "836991"]),
        ("Cost of sales", CanonicalKey.COST_OF_SALES, ["-178355", "-188541"]),
        ("Gross profit", CanonicalKey.GROSS_PROFIT, ["819647", "648450"]),
        # The model swapped this row's columns: the page shows it.
        ("Tax on loss", CanonicalKey.TAX, ["45512", "61882"]),
    ]
    table = StatementTable(
        page_number=1,
        statement=Statement.INCOME_STATEMENT,
        title="Consolidated profit and loss account",
        unit="EUR",
        scale=Scale.UNITS,
        columns=[
            TableColumn(header="2026", period_end="2026-06-30", period_months=12),
            TableColumn(header="2025", period_end="2024-06-30", period_months=12),  # off by one
        ],
        rows=[TableRow(label=label, canonical_key=key, values=v) for label, key, v in rows],
    )
    llm = FakeLLM().queue(classification(), triage, ExtractionResult(tables=[table], facts=[]))

    result = await ingest_document(scanned_pnl, llm, IngestionConfig(page_image_dpi=50))

    statuses = {(f.fact.label, f.fact.period_end): f.status for f in result.facts}
    assert statuses[("Turnover", "2026-06-30")] is Verification.VERIFIED_TABLE
    assert statuses[("Turnover", "2025-06-30")] is Verification.VERIFIED_TABLE  # printed year
    assert statuses[("Tax on loss", "2026-06-30")] is Verification.WRONG_COLUMN
    assert statuses[("Tax on loss", "2025-06-30")] is Verification.WRONG_COLUMN
    (gross_profit_check,) = [
        c for c in result.checks if c.name == "gross_profit_ties" and "2026" in c.detail
    ]
    assert gross_profit_check.passed
