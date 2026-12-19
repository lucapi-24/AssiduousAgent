"""Deterministic checks on extracted facts. Nothing here calls an LLM."""

import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from uuid import UUID

from agents.ingestion.layout import CellCheck, TableLayout, locate
from agents.ingestion.schemas import CanonicalKey, DocumentType, ExtractedFact, FactKind
from agents.ingestion.tables import Cell
from docproc import PageContent, find_amount
from docproc.numbers import SCALE_FACTOR
from fin_engine import CheckResult


class Verification(StrEnum):
    VERIFIED = "verified"  # found in the page's text layer
    VERIFIED_OCR = "verified_ocr"  # found in OCR text of a scanned page
    # Row and column confirmed from word positions on the page, and the digits found there.
    VERIFIED_TABLE = "verified_table"
    # The number is printed in another column of that row: the model gave it the wrong period.
    WRONG_COLUMN = "wrong_column"
    NEEDS_REVIEW_SCAN = "needs_review_scan"  # scanned page, OCR could not confirm the digits
    NUMBER_NOT_ON_PAGE = "number_not_on_page"
    QUOTE_NOT_ON_PAGE = "quote_not_on_page"
    INVALID_VALUE = "invalid_value"
    UNKNOWN_PAGE = "unknown_page"


VERIFIED_STATUSES = frozenset(
    {Verification.VERIFIED, Verification.VERIFIED_OCR, Verification.VERIFIED_TABLE}
)


@dataclass(frozen=True, slots=True)
class VerifiedFact:
    fact: ExtractedFact
    status: Verification
    amount: Decimal | None  # in units (scale applied); None for narrative facts

    @property
    def is_verified(self) -> bool:
        return self.status in VERIFIED_STATUSES


_SPACES = re.compile(r"\s+")
_WORD = re.compile(r"[a-z0-9]+")
OCR_QUOTE_OVERLAP = 0.6


def _quote_found(quote: str, text: str, *, lenient: bool) -> bool:
    norm_quote = _SPACES.sub(" ", quote).strip().lower()
    norm_text = _SPACES.sub(" ", text).lower()
    if norm_quote and norm_quote in norm_text:
        return True
    # Layout text and OCR break quotes across columns and misread characters: fall back to
    # the share of the quote's words that appear on the page.
    words = _WORD.findall(norm_quote)
    if not words:
        return False
    page_words = set(_WORD.findall(norm_text))
    overlap = sum(w in page_words for w in words) / len(words)
    return overlap >= (OCR_QUOTE_OVERLAP if lenient else 0.9)


def verify_fact(fact: ExtractedFact, pages: dict[int, PageContent]) -> VerifiedFact:
    page = pages.get(fact.page_number)
    if page is None:
        return VerifiedFact(fact, Verification.UNKNOWN_PAGE, None)
    lenient = page.ocr_used
    text = page.searchable_text
    found = Verification.VERIFIED_OCR if page.ocr_used else Verification.VERIFIED
    if fact.kind is FactKind.NARRATIVE or fact.value is None:
        ok = _quote_found(fact.quote, text, lenient=lenient)
        return VerifiedFact(fact, found if ok else Verification.QUOTE_NOT_ON_PAGE, None)
    try:
        printed = Decimal(fact.value.replace(",", "").strip())
    except InvalidOperation:
        return VerifiedFact(fact, Verification.INVALID_VALUE, None)
    amount = printed * SCALE_FACTOR[fact.scale]
    if find_amount(amount, text, fact.scale, lenient=lenient):
        return VerifiedFact(fact, found, amount)
    # OCR of poor scans misreads digits (5/6, 8/6). The model also saw the page image, so an
    # unconfirmed number on a scan goes to human review; the statement checks still apply.
    missing = Verification.NEEDS_REVIEW_SCAN if page.ocr_used else Verification.NUMBER_NOT_ON_PAGE
    return VerifiedFact(fact, missing, amount)


def _with_position(checked: VerifiedFact, cell: Cell, layout: TableLayout | None) -> VerifiedFact:
    """Refine a table fact's status with the positional check (see ``layout``)."""
    if layout is None or checked.fact.value is None or checked.amount is None:
        return checked
    position = layout.check(cell.row, cell.column, checked.fact.value)
    if position is CellCheck.OTHER_COLUMN:
        return VerifiedFact(checked.fact, Verification.WRONG_COLUMN, checked.amount)
    digits_confirmed = position is CellCheck.MATCH or checked.is_verified
    if position in {CellCheck.MATCH, CellCheck.SIMILAR} and digits_confirmed:
        return VerifiedFact(checked.fact, Verification.VERIFIED_TABLE, checked.amount)
    return checked


def verify_facts(
    facts: Iterable[ExtractedFact],
    pages: Sequence[PageContent],
    cells: Sequence[Cell | None] | None = None,
) -> list[VerifiedFact]:
    """Check every fact against its page; ``cells`` (parallel to ``facts``) adds the
    positional check for facts that came from a table."""
    by_number = {p.page_number: p for p in pages}
    facts = list(facts)
    cells = list(cells) if cells is not None else [None] * len(facts)
    layouts: dict[int, TableLayout | None] = {}
    checked = []
    for fact, cell in zip(facts, cells, strict=True):
        result = verify_fact(fact, by_number)
        if cell is not None and fact.page_number in by_number:
            key = id(cell.table)
            if key not in layouts:
                layouts[key] = locate(cell.table, by_number[fact.page_number])
            result = _with_position(result, cell, layouts[key])
        checked.append(result)
    return checked


# --- Statement arithmetic -------------------------------------------------------------------

PeriodKey = tuple[str | None, int | None]


def _amounts_by_period(
    facts: Iterable[VerifiedFact],
) -> dict[PeriodKey, dict[CanonicalKey, Decimal]]:
    grouped: dict[PeriodKey, dict[CanonicalKey, Decimal]] = defaultdict(dict)
    for vf in facts:
        # Scan figures the OCR could not confirm still take part: the arithmetic is their check.
        if (
            (vf.is_verified or vf.status is Verification.NEEDS_REVIEW_SCAN)
            and vf.amount is not None
            and vf.fact.canonical_key is not CanonicalKey.OTHER
        ):
            key = (vf.fact.period_end, vf.fact.period_months)
            grouped[key].setdefault(vf.fact.canonical_key, vf.amount)
    return grouped


def _check(
    name: str, period: PeriodKey, lhs: Decimal, rhs: Decimal, tolerance: Decimal
) -> CheckResult:
    diff = lhs - rhs
    return CheckResult(
        name=name,
        passed=abs(diff) <= tolerance,
        difference=diff,
        detail=f"{period[0]} ({period[1]}m): {lhs} vs {rhs}",
    )


def statement_checks(facts: Sequence[VerifiedFact], tolerance: Decimal) -> list[CheckResult]:
    """Arithmetic ties that must hold within a document, per period, when the lines exist."""
    k = CanonicalKey
    results: list[CheckResult] = []
    for period, a in _amounts_by_period(facts).items():
        if {k.REVENUE, k.COST_OF_SALES, k.GROSS_PROFIT} <= a.keys():
            results.append(
                _check(
                    "gross_profit_ties",
                    period,
                    a[k.GROSS_PROFIT],
                    a[k.REVENUE] - abs(a[k.COST_OF_SALES]),
                    tolerance,
                )
            )
        if {k.TOTAL_ASSETS, k.TOTAL_LIABILITIES, k.TOTAL_EQUITY} <= a.keys():
            results.append(
                _check(
                    "balance_sheet_balances",
                    period,
                    a[k.TOTAL_ASSETS],
                    abs(a[k.TOTAL_LIABILITIES]) + a[k.TOTAL_EQUITY],
                    tolerance,
                )
            )
        if {k.NET_ASSETS, k.TOTAL_EQUITY} <= a.keys():
            results.append(
                _check(
                    "net_assets_equal_equity", period, a[k.NET_ASSETS], a[k.TOTAL_EQUITY], tolerance
                )
            )
        if {k.OPENING_CASH, k.NET_CHANGE_IN_CASH, k.CLOSING_CASH} <= a.keys():
            results.append(
                _check(
                    "cash_reconciles",
                    period,
                    a[k.OPENING_CASH] + a[k.NET_CHANGE_IN_CASH],
                    a[k.CLOSING_CASH],
                    tolerance,
                )
            )
    return results


# --- Cross-document reconciliation ----------------------------------------------------------

# Audited, complete documents win over summaries.
SOURCE_PRIORITY = {
    DocumentType.ANNUAL_REPORT: 0,
    DocumentType.ADMISSION_DOCUMENT: 1,
    DocumentType.PRELIMINARY_RESULTS: 2,
    DocumentType.INTERIM_RESULTS: 3,
    DocumentType.TRADING_UPDATE: 4,
    DocumentType.INVESTOR_PRESENTATION: 5,
    DocumentType.CAPITAL_MARKETS: 6,
    DocumentType.AGM_STATEMENT: 7,
    DocumentType.OTHER: 8,
}
RELATIVE_TOLERANCE = Decimal("0.005")


@dataclass(frozen=True, slots=True)
class SourcedFact:
    source_id: UUID  # identifies the fact or document to the caller
    document_type: DocumentType
    fact: VerifiedFact


@dataclass(frozen=True, slots=True)
class Resolution:
    key: CanonicalKey
    period_end: str | None
    period_months: int | None
    chosen: SourcedFact
    conflicting: list[SourcedFact]


def reconcile(facts: Iterable[SourcedFact]) -> list[Resolution]:
    """Pick one value per (key, period) across documents and report disagreements."""
    groups: dict[tuple[CanonicalKey, str | None, int | None], list[SourcedFact]] = defaultdict(list)
    for sf in facts:
        f = sf.fact.fact
        if sf.fact.amount is not None and f.canonical_key is not CanonicalKey.OTHER:
            groups[(f.canonical_key, f.period_end, f.period_months)].append(sf)
    resolutions = []
    for (key, period_end, months), candidates in groups.items():
        ranked = sorted(
            candidates,
            key=lambda s: (not s.fact.is_verified, SOURCE_PRIORITY[s.document_type]),
        )
        chosen = ranked[0]
        assert chosen.fact.amount is not None  # noqa: S101 - filtered above
        base = chosen.fact.amount
        tolerance = max(abs(base) * RELATIVE_TOLERANCE, SCALE_FACTOR[chosen.fact.fact.scale])
        conflicting = [
            s
            for s in ranked[1:]
            if s.fact.amount is not None and abs(s.fact.amount - base) > tolerance
        ]
        resolutions.append(Resolution(key, period_end, months, chosen, conflicting))
    return resolutions
