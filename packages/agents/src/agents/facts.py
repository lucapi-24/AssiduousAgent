"""Extracted facts as the later stages see them, and their mapping to model lines.

A ``FactRecord`` is one verified fact with the ids needed to cite it. The worker builds them
from the database; the command-line tools build them from ingestion reports (JSON files written
by ``python -m agents.ingestion --out``).
"""

import json
import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from agents.contracts import Citation
from agents.ingestion.schemas import (
    CanonicalKey,
    DocumentClassification,
    DocumentType,
    ExtractedFact,
    FactKind,
    Statement,
)
from agents.ingestion.verify import SOURCE_PRIORITY, Verification
from docproc.numbers import SCALE_FACTOR
from fin_engine import Figure, Line

# Facts whose number was confirmed on the page, or is on a scan the statement checks will test.
USABLE_NUMBERS = frozenset(
    {
        Verification.VERIFIED,
        Verification.VERIFIED_OCR,
        Verification.VERIFIED_TABLE,
        Verification.NEEDS_REVIEW_SCAN,
    }
)
# Narrative facts may be cited only if their quote was found on the page.
CITABLE_QUOTES = frozenset(
    {Verification.VERIFIED, Verification.VERIFIED_OCR, Verification.VERIFIED_TABLE}
)
ANNUAL_MONTHS = 12


@dataclass(frozen=True, slots=True)
class FactRecord:
    id: uuid.UUID
    document_id: uuid.UUID
    document_type: DocumentType
    document_period_end: date | None
    fact: ExtractedFact
    status: Verification
    amount: Decimal | None  # in units (scale applied)

    @property
    def period_end(self) -> date | None:
        return _parse_date(self.fact.period_end)

    def citation(self) -> Citation:
        quote = self.fact.quote.strip() or self.fact.label
        return Citation(document_id=self.document_id, page=self.fact.page_number, quote=quote)


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


# (statement the fact was printed in, canonical key) → model line. Keys that mean something
# else in another statement (tax paid vs tax charge, working-capital movements) are not mapped.
_P, _B, _C = Statement.INCOME_STATEMENT, Statement.BALANCE_SHEET, Statement.CASH_FLOW
K = CanonicalKey
LINE_MAP: dict[tuple[Statement, CanonicalKey], Line] = {
    (_P, K.REVENUE): Line.REVENUE,
    (_P, K.COST_OF_SALES): Line.COST_OF_SALES,
    (_P, K.GROSS_PROFIT): Line.GROSS_PROFIT,
    (_P, K.OTHER_OPERATING_INCOME): Line.OTHER_OPERATING_INCOME,
    (_P, K.DISTRIBUTION_COSTS): Line.DISTRIBUTION_COSTS,
    (_P, K.ADMINISTRATIVE_EXPENSES): Line.ADMINISTRATIVE_EXPENSES,
    (_P, K.EXCEPTIONAL_ITEMS): Line.EXCEPTIONAL_ITEMS,
    (_P, K.DEPRECIATION_AMORTISATION): Line.DEPRECIATION_AMORTISATION,
    (_P, K.OPERATING_PROFIT): Line.OPERATING_PROFIT,
    (_P, K.FINANCE_INCOME): Line.FINANCE_INCOME,
    (_P, K.FINANCE_COSTS): Line.FINANCE_COSTS,
    (_P, K.PROFIT_BEFORE_TAX): Line.PROFIT_BEFORE_TAX,
    (_P, K.TAX): Line.TAX,
    (_P, K.NET_INCOME): Line.NET_INCOME,
    (_B, K.INTANGIBLE_ASSETS): Line.INTANGIBLE_ASSETS,
    (_B, K.PROPERTY_PLANT_EQUIPMENT): Line.PROPERTY_PLANT_EQUIPMENT,
    (_B, K.INVESTMENTS): Line.INVESTMENTS,
    (_B, K.INVENTORIES): Line.INVENTORIES,
    (_B, K.TRADE_RECEIVABLES): Line.TRADE_RECEIVABLES,
    (_B, K.OTHER_RECEIVABLES): Line.OTHER_RECEIVABLES,
    (_B, K.CASH): Line.CASH,
    (_B, K.TOTAL_ASSETS): Line.TOTAL_ASSETS,
    (_B, K.TRADE_PAYABLES): Line.TRADE_PAYABLES,
    (_B, K.OTHER_PAYABLES): Line.OTHER_PAYABLES,
    (_B, K.BORROWINGS_CURRENT): Line.BORROWINGS_CURRENT,
    (_B, K.BORROWINGS_NON_CURRENT): Line.BORROWINGS_NON_CURRENT,
    (_B, K.LEASE_LIABILITIES): Line.LEASE_LIABILITIES,
    (_B, K.DEFERRED_INCOME): Line.DEFERRED_INCOME,
    (_B, K.DEFERRED_CONSIDERATION): Line.DEFERRED_CONSIDERATION,
    (_B, K.CURRENT_LIABILITIES): Line.CURRENT_LIABILITIES,
    (_B, K.NON_CURRENT_LIABILITIES): Line.NON_CURRENT_LIABILITIES,
    (_B, K.TOTAL_LIABILITIES): Line.TOTAL_LIABILITIES,
    (_B, K.NET_ASSETS): Line.TOTAL_EQUITY,  # net assets equal total equity by definition
    (_B, K.SHARE_CAPITAL): Line.SHARE_CAPITAL,
    (_B, K.SHARE_PREMIUM): Line.SHARE_PREMIUM,
    (_B, K.RETAINED_EARNINGS): Line.RETAINED_EARNINGS,
    (_B, K.OTHER_RESERVES): Line.OTHER_RESERVES,
    (_B, K.TOTAL_EQUITY): Line.TOTAL_EQUITY,
    (_C, K.CASH_FROM_OPERATIONS): Line.CASH_FROM_OPERATIONS,
    (_C, K.DEPRECIATION_AMORTISATION): Line.DEPRECIATION_AMORTISATION,
    (_C, K.CAPEX): Line.CAPEX,
    (_C, K.CAPITALISED_DEVELOPMENT): Line.CAPITALISED_DEVELOPMENT,
    (_C, K.CASH_FROM_INVESTING): Line.CASH_FROM_INVESTING,
    (_C, K.PROCEEDS_SHARE_ISSUE): Line.PROCEEDS_SHARE_ISSUE,
    (_C, K.PROCEEDS_BORROWINGS): Line.PROCEEDS_BORROWINGS,
    (_C, K.REPAYMENT_BORROWINGS): Line.REPAYMENT_BORROWINGS,
    (_C, K.CASH_FROM_FINANCING): Line.CASH_FROM_FINANCING,
    (_C, K.NET_CHANGE_IN_CASH): Line.NET_CHANGE_IN_CASH,
    (_C, K.OPENING_CASH): Line.OPENING_CASH,
    (_C, K.CLOSING_CASH): Line.CLOSING_CASH,
}
# Where a line is normally printed: figures from there rank before the same key elsewhere
# (e.g. D&A on the face of the P&L before the add-back in the cash flow statement).
_HOME = {line: statement for (statement, _), line in LINE_MAP.items()}
# Balance sheet notes break down the liabilities a balance sheet may print only as lumps.
_N = Statement.BALANCE_SHEET_NOTE
NOTE_LINES = frozenset(
    {
        Line.TRADE_PAYABLES,
        Line.OTHER_PAYABLES,
        Line.BORROWINGS_CURRENT,
        Line.BORROWINGS_NON_CURRENT,
        Line.LEASE_LIABILITIES,
        Line.DEFERRED_INCOME,
        Line.DEFERRED_CONSIDERATION,
    }
)
LINE_MAP.update(
    {(_N, key): line for (s, key), line in list(LINE_MAP.items()) if s is _B and line in NOTE_LINES}
)
_KPI_LINES = {K.CUSTOMER_COUNT: Line.CUSTOMER_COUNT, K.HEADCOUNT: Line.HEADCOUNT}
_HOME[Line.DEPRECIATION_AMORTISATION] = Statement.INCOME_STATEMENT
_FLOW_STATEMENTS = frozenset({Statement.INCOME_STATEMENT, Statement.CASH_FLOW})


def _line_for(fact: ExtractedFact) -> Line | None:
    if fact.kind is FactKind.KPI:
        return _KPI_LINES.get(fact.canonical_key)
    if fact.kind is not FactKind.LINE_ITEM:
        return None
    return LINE_MAP.get((fact.statement, fact.canonical_key))


def annual_year_ends(records: Iterable[FactRecord]) -> list[date]:
    """Fiscal year ends covered by a full-year P&L or cash flow, oldest first."""
    ends = {
        r.period_end
        for r in records
        if r.fact.kind is FactKind.LINE_ITEM
        and r.amount is not None
        and r.status in USABLE_NUMBERS
        and r.fact.statement in _FLOW_STATEMENTS
        and r.fact.period_months == ANNUAL_MONTHS
        and r.period_end is not None
    }
    return sorted(e for e in ends if e is not None)


def _next_year(day: date) -> date:
    try:
        return day.replace(year=day.year + 1)
    except ValueError:  # 29 February
        return day.replace(year=day.year + 1, day=28)


def _misdated_opening_cash(records: Sequence[FactRecord]) -> set[uuid.UUID]:
    """Documents whose "cash at beginning of year" facts are dated at the start of the year.

    The model sometimes dates that row by the day the balance refers to (30 June 2025 for the
    FY2026 column) instead of by its column. Then every opening date sits one year before a
    cash flow column of the same document, and some opening date matches no column at all.
    Those documents' opening cash is moved to the column it was printed in.
    """
    opening: dict[uuid.UUID, set[date]] = defaultdict(set)
    columns: dict[uuid.UUID, set[date]] = defaultdict(set)
    for r in records:
        end = r.period_end
        if end is None or r.fact.statement is not Statement.CASH_FLOW:
            continue
        if r.fact.canonical_key is K.OPENING_CASH:
            opening[r.document_id].add(end)
        elif r.fact.period_months == ANNUAL_MONTHS:
            columns[r.document_id].add(end)
    return {
        doc
        for doc, dates in opening.items()
        if not dates <= columns[doc] and {_next_year(d) for d in dates} <= columns[doc]
    }


def to_figures(records: Iterable[FactRecord]) -> list[Figure]:
    """Usable numeric facts as engine figures, ranked by source quality.

    Rank: audited/complete documents first, then the most recent document of that type
    (restated comparatives), then the line's own statement before others. Interim (6-month)
    flows are left for the monthly budget.
    """
    records = list(records)
    shifted = _misdated_opening_cash(records)
    # A balance sheet that prints its own breakdown of liabilities wins: a note on the same
    # date in the same document would count the same payables twice (e.g. "trade and other
    # payables" on the face, trade and other apart in the note).
    itemised = {
        (r.document_id, r.period_end)
        for r in records
        if r.fact.statement is Statement.BALANCE_SHEET and _line_for(r.fact) in NOTE_LINES
    }
    figures = []
    for r in records:
        line = _line_for(r.fact)
        end = r.period_end
        if r.fact.statement is _N and (r.document_id, end) in itemised:
            continue
        if line is Line.OPENING_CASH and end is not None and r.document_id in shifted:
            end = _next_year(end)
        if line is None or end is None or r.amount is None or r.status not in USABLE_NUMBERS:
            continue
        if r.fact.statement in _FLOW_STATEMENTS and r.fact.period_months != ANNUAL_MONTHS:
            continue
        recency = -(r.document_period_end.toordinal() if r.document_period_end else 0)
        off_home = int(r.fact.kind is FactKind.LINE_ITEM and _HOME[line] != r.fact.statement)
        figures.append(
            Figure(
                line=line,
                period_end=end,
                amount=r.amount,
                source=str(r.id),
                label=r.fact.label,
                rank=(SOURCE_PRIORITY[r.document_type], recency, off_home),
            )
        )
    return figures


def citations(sources: Iterable[str], records: Mapping[str, FactRecord]) -> list[Citation]:
    """Citations for engine source ids; ids that are not facts (e.g. overrides) are skipped."""
    found: dict[str, Citation] = {}
    for source in sources:
        record = records.get(source)
        if record is not None:
            found.setdefault(source, record.citation())
    return list(found.values())


def source_index(sources: Iterable[str], records: Mapping[str, FactRecord]) -> dict[str, Any]:
    """Fact id → citation and label, so a UI can show where each number came from."""
    index: dict[str, Any] = {}
    for source in sources:
        record = records.get(source)
        if record is not None and source not in index:
            index[source] = {
                **record.citation().model_dump(mode="json"),
                "label": record.fact.label,
                "verification": record.status.value,
            }
    return index


# --- Ingestion reports (JSON) ----------------------------------------------------------------


def load_report(path: Path) -> list[FactRecord]:
    """Facts of one ``python -m agents.ingestion --out`` report, with stable ids."""
    raw: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return records_from_report(raw, document_key=path.name)


def records_from_report(raw: Mapping[str, Any], *, document_key: str) -> list[FactRecord]:
    classification = DocumentClassification.model_validate(raw["classification"])
    document_id = uuid.uuid5(uuid.NAMESPACE_URL, f"assiduous:document:{document_key}")
    records = []
    for index, item in enumerate(raw.get("facts", [])):
        fact = ExtractedFact.model_validate(
            {k: v for k, v in item.items() if k in ExtractedFact.model_fields}
        )
        records.append(
            FactRecord(
                id=uuid.uuid5(document_id, str(index)),
                document_id=document_id,
                document_type=classification.document_type,
                document_period_end=_parse_date(classification.financial_period_end),
                fact=fact,
                status=Verification(item["status"]),
                amount=_amount(item.get("amount"), fact),
            )
        )
    return records


def _amount(raw: object, fact: ExtractedFact) -> Decimal | None:
    if isinstance(raw, str) and raw not in {"", "None"}:
        return Decimal(raw)
    if fact.value:  # older reports did not store the scaled amount
        try:
            return Decimal(fact.value.replace(",", "")) * SCALE_FACTOR[fact.scale]
        except ArithmeticError:
            return None
    return None


def load_reports(paths: Sequence[Path]) -> list[FactRecord]:
    return [record for path in paths for record in load_report(path)]
