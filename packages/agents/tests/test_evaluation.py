import json
from decimal import Decimal
from pathlib import Path

import pytest

from agents.ingestion.evaluation import (
    Candidate,
    GoldValue,
    Outcome,
    candidates_from_report,
    evaluate,
    evaluate_files,
    load_gold,
)

FIXTURES = Path(__file__).parent / "fixtures"
GOLD = FIXTURES / "gold"
GOLD_SETS = sorted(GOLD.glob("*.json"))


def _value(gold: list[GoldValue], page: int, label: str, period: str) -> Decimal:
    return next(g.value for g in gold if (g.page, g.label, g.period_end) == (page, label, period))


@pytest.mark.parametrize("path", GOLD_SETS, ids=lambda p: p.stem)
def test_gold_sets_tie(path: Path) -> None:
    """The gold sets are hand-made: their own subtotals must add up before they judge anything."""
    gold = load_gold(path)
    totals = {
        "senus_annual_report_fy2026": [
            (11, "Gross profit", [(11, "Turnover"), (11, "Cost of sales")]),
            (
                17,
                "Net cash used in investment activities",
                [
                    (17, "Payments to acquire intangible assets"),
                    (17, "Payments to acquire tangible assets"),
                    (17, "Receipts from sales of tangible assets"),
                ],
            ),
            (
                17,
                "Cash and cash equivalents at end of financial year",
                [
                    (17, "Cash and cash equivalents at beginning of financial year"),
                    (17, "Net decrease in cash and cash equivalents"),
                ],
            ),
            (
                27,
                "Amounts falling due within one year",
                [
                    (27, "Amounts owed to credit institutions"),
                    (27, "Net obligations under finance leases and hire purchase contracts"),
                    (27, "Trade creditors"),
                    (27, "Taxation"),
                    (27, "Directors' current accounts"),
                    (27, "Deferred and contingent acquisition consideration"),
                    (27, "Accruals"),
                ],
            ),
            (
                27,
                "Amounts falling due after more than one year",
                [
                    (27, "Bank loan"),
                    (27, "Finance leases and hire purchase contracts"),
                    (27, "Accrued expenditure"),
                ],
            ),
            (
                13,
                "Net assets/(liabilities)",
                [
                    (13, "Total assets less current liabilities"),
                    (13, "Creditors: amounts falling due after more than one year"),
                    (13, "Provisions for liabilities"),
                ],
            ),
        ],
        "blk_preliminary_results_fy2026": [
            (6, "Gross profit", [(6, "Turnover"), (6, "Cost of sales")]),
            (
                8,
                "Net current assets",
                [(8, "Current assets"), (8, "Creditors: amounts falling due within one year")],
            ),
            (
                15,
                "Cash and cash equivalents at end of year",
                [
                    (15, "Cash and cash equivalents at beginning of year"),
                    (15, "Net increase in cash and cash equivalents"),
                ],
            ),
        ],
    }[path.stem]
    for period in ("2026-06-30", "2025-06-30"):
        for page, total, parts in totals:
            values = [
                g.value for g in gold if g.period_end == period and (g.page, g.label) in parts
            ]
            if len(values) == len(parts):
                assert sum(values) == _value(gold, page, total, period), (total, period)


def test_stored_gemini_extraction_scores_against_senus_gold() -> None:
    # The stored run (extraction v2) read the three statements; the creditors note on page 27
    # joined the gold set with extraction v3.
    gold = [g for g in load_gold(GOLD / "senus_annual_report_fy2026.json") if g.page != 27]
    report = json.loads((FIXTURES / "senus_annual_report_fy2026.json").read_text("utf-8"))
    result = evaluate(gold, candidates_from_report(report))
    assert result.summary()["accuracy"] == 1.0
    assert result.key_accuracy == 1.0


def _gold_cash() -> list[GoldValue]:
    gold = load_gold(GOLD / "senus_annual_report_fy2026.json")
    return [
        g for g in gold if g.page == 17 and g.label.lower().startswith("cash and cash equivalents")
    ]


def test_outcomes_tell_wrong_period_from_wrong_value_and_missing() -> None:
    gold = _gold_cash()  # opening and closing cash, FY2026 and FY2025
    label = "Cash and cash equivalents at beginning of financial year"
    found = [
        # FY2026 opening dated a year early, as Gemini once did.
        Candidate(0, 17, label, "opening_cash", "2025-06-30", Decimal(140135)),
        Candidate(1, 17, label, "opening_cash", "2025-06-30", Decimal(424630)),  # misread
        Candidate(
            2, 17, "Cash at end of financial year", "closing_cash", "2026-06-30", Decimal(135222)
        ),
        Candidate(3, 17, "Something else", "other", "2026-06-30", Decimal(1)),
    ]

    result = evaluate(gold, found)

    outcomes = {(m.gold.label[:30], m.gold.period_end): m.outcome for m in result.matches}
    assert outcomes == {
        ("Cash and cash equivalents at b", "2026-06-30"): Outcome.WRONG_PERIOD,
        ("Cash and cash equivalents at b", "2025-06-30"): Outcome.WRONG_VALUE,
        ("Cash and cash equivalents at e", "2026-06-30"): Outcome.CORRECT,
        ("Cash and cash equivalents at e", "2025-06-30"): Outcome.MISSING,
    }
    assert [c.index for c in result.extra] == [3]


def test_report_facts_without_amount_are_read_from_value_and_scale(tmp_path: Path) -> None:
    report = {
        "facts": [
            {
                "page_number": 11,
                "label": "Turnover",
                "canonical_key": "revenue",
                "period_end": "2026-06-30",
                "value": "998.002",
                "scale": "thousands",
                "kind": "line_item",
            },
        ]
    }
    path = tmp_path / "report.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    result = evaluate_files(GOLD / "senus_annual_report_fy2026.json", path)
    assert result.count(Outcome.CORRECT) == 1
