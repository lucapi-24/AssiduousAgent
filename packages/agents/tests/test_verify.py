from decimal import Decimal
from uuid import uuid4

from agents.ingestion.schemas import (
    CanonicalKey,
    DocumentType,
    ExtractedFact,
    FactKind,
    Statement,
)
from agents.ingestion.verify import (
    SourcedFact,
    Verification,
    VerifiedFact,
    reconcile,
    statement_checks,
    verify_fact,
)
from docproc import PageContent, Scale

PAGE = PageContent(
    page_number=7,
    text=(
        "Group statement of financial position   2026      2025\n"
        "                                       £'000     £'000\n"
        "Total assets                           12,400     9,100\n"
        "Total liabilities                      (7,400)   (5,000)\n"
        "Total equity                            5,000     4,100\n"
        "The Board expects revenue to exceed £50m in FY27."
    ),
)


def make(
    key: CanonicalKey,
    value: str | None,
    *,
    kind: FactKind = FactKind.LINE_ITEM,
    quote: str = "",
    period: str = "2026-06-30",
    page: int = 7,
) -> ExtractedFact:
    return ExtractedFact(
        kind=kind,
        statement=Statement.BALANCE_SHEET,
        canonical_key=key,
        label=key.value,
        period_end=period,
        period_months=0,
        value=value,
        unit="GBP" if value else "text",
        scale=Scale.THOUSANDS,
        page_number=page,
        quote=quote or f"{key.value} {value}",
        text=None,
    )


def test_number_on_page_is_verified_in_units() -> None:
    vf = verify_fact(make(CanonicalKey.TOTAL_ASSETS, "12400"), {7: PAGE})
    assert vf.status is Verification.VERIFIED
    assert vf.amount == Decimal(12_400_000)


def test_number_not_on_page() -> None:
    vf = verify_fact(make(CanonicalKey.TOTAL_ASSETS, "12500"), {7: PAGE})
    assert vf.status is Verification.NUMBER_NOT_ON_PAGE


def test_unknown_page_and_invalid_value() -> None:
    assert (
        verify_fact(make(CanonicalKey.CASH, "1", page=3), {7: PAGE}).status
        is Verification.UNKNOWN_PAGE
    )
    assert (
        verify_fact(make(CanonicalKey.CASH, "n/a"), {7: PAGE}).status is Verification.INVALID_VALUE
    )


def test_narrative_fact_needs_its_quote_on_the_page() -> None:
    ok = make(
        CanonicalKey.OTHER,
        None,
        kind=FactKind.NARRATIVE,
        quote="The Board expects revenue to exceed £50m in FY27.",
    )
    bad = make(
        CanonicalKey.OTHER,
        None,
        kind=FactKind.NARRATIVE,
        quote="The Board expects to double headcount next year.",
    )
    assert verify_fact(ok, {7: PAGE}).status is Verification.VERIFIED
    assert verify_fact(bad, {7: PAGE}).status is Verification.QUOTE_NOT_ON_PAGE


def test_balance_sheet_check_uses_verified_facts() -> None:
    facts = [verify_fact(make(CanonicalKey.TOTAL_ASSETS, v1), {7: PAGE}) for v1 in ["12400"]] + [
        verify_fact(make(CanonicalKey.TOTAL_LIABILITIES, "-7400"), {7: PAGE}),
        verify_fact(make(CanonicalKey.TOTAL_EQUITY, "5000"), {7: PAGE}),
    ]
    (check,) = statement_checks(facts, tolerance=Decimal(1000))
    assert check.name == "balance_sheet_balances"
    assert check.passed


def _sourced(doc_type: DocumentType, amount: int, *, verified: bool = True) -> SourcedFact:
    status = Verification.VERIFIED if verified else Verification.NUMBER_NOT_ON_PAGE
    vf = VerifiedFact(make(CanonicalKey.REVENUE, str(amount)), status, Decimal(amount) * 1000)
    return SourcedFact(uuid4(), doc_type, vf)


def test_reconcile_prefers_audited_report_and_flags_conflicts() -> None:
    annual = _sourced(DocumentType.ANNUAL_REPORT, 20_712)
    interim_same = _sourced(DocumentType.INTERIM_RESULTS, 20_700)  # within 0.5%
    presentation_diff = _sourced(DocumentType.INVESTOR_PRESENTATION, 21_500)

    (resolution,) = reconcile([interim_same, presentation_diff, annual])

    assert resolution.chosen is annual
    assert resolution.conflicting == [presentation_diff]


def test_reconcile_prefers_verified_over_priority() -> None:
    annual_unverified = _sourced(DocumentType.ANNUAL_REPORT, 20_712, verified=False)
    prelim = _sourced(DocumentType.PRELIMINARY_RESULTS, 20_712)
    (resolution,) = reconcile([annual_unverified, prelim])
    assert resolution.chosen is prelim
