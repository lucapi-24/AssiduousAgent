from datetime import date
from decimal import Decimal

import pytest

from fin_engine import (
    DriverKey,
    Figure,
    Kpi,
    Line,
    Method,
    Override,
    apply_document_value,
    apply_override,
    baseline_drivers,
    build_historicals,
    compute_kpis,
)

FY25, FY26 = date(2025, 6, 30), date(2026, 6, 30)


def year(end: date, revenue: int, admin: int, cash: int, capex: int) -> list[Figure]:
    def f(line: Line, amount: int) -> Figure:
        return Figure(line, end, Decimal(amount), f"{line}-{end.year}")

    return [
        f(Line.REVENUE, revenue),
        f(Line.GROSS_PROFIT, revenue * 8 // 10),
        f(Line.ADMINISTRATIVE_EXPENSES, admin),
        f(Line.OPERATING_PROFIT, revenue * 8 // 10 + admin),
        f(Line.DEPRECIATION_AMORTISATION, 10),
        f(Line.CASH_FROM_OPERATIONS, revenue * 8 // 10 + admin + 10),
        f(Line.CAPEX, capex),
        f(Line.CASH, cash),
        f(Line.TRADE_RECEIVABLES, revenue // 4),
        f(Line.PROPERTY_PLANT_EQUIPMENT, 100),
    ]


@pytest.fixture
def history() -> tuple:  # type: ignore[type-arg]
    h = build_historicals(
        [*year(FY25, 800, -900, 500, -8), *year(FY26, 1000, -1100, 240, -500)], [FY25, FY26]
    )
    return h, compute_kpis(h)


def test_kpis(history: tuple) -> None:  # type: ignore[type-arg]
    _, kpis = history
    fy26 = kpis[1].values
    assert fy26[Kpi.REVENUE_GROWTH] == Decimal("0.25")
    assert fy26[Kpi.GROSS_MARGIN] == Decimal("0.8")
    assert fy26[Kpi.EBITDA] == Decimal(-290)  # 800 - 1100 + 10
    assert fy26[Kpi.FREE_CASH_FLOW] == Decimal(-790)  # -290 - 500
    assert fy26[Kpi.RUNWAY_MONTHS] == Decimal(240) / (Decimal(790) / 12)
    assert fy26[Kpi.DEBTOR_DAYS] == Decimal(365) / 4
    assert Kpi.REVENUE_GROWTH not in kpis[0].values  # no prior year


def test_baseline_drivers_cite_their_lines_and_flag_volatility(history: tuple) -> None:  # type: ignore[type-arg]
    h, kpis = history
    drivers = {d.key: d for d in baseline_drivers(h, kpis)}
    growth = drivers[DriverKey.REVENUE_GROWTH]
    assert growth.value == Decimal("0.25")
    assert growth.method is Method.HISTORICAL
    assert set(growth.sources) == {"revenue-2025", "revenue-2026"}
    assert growth.basis == ("FY2025", "FY2026")
    assert drivers[DriverKey.INVESTMENT_TO_REVENUE].warnings  # 1% -> 50%
    assert DriverKey.CUSTOMER_COUNT not in drivers  # no data, no driver


def test_document_value_keeps_the_baseline(history: tuple) -> None:  # type: ignore[type-arg]
    h, kpis = history
    growth = next(d for d in baseline_drivers(h, kpis) if d.key is DriverKey.REVENUE_GROWTH)
    updated = apply_document_value(growth, Decimal("0.5"), "2030 target", ["fact-1"])
    assert (updated.value, updated.baseline, updated.method) == (
        Decimal("0.5"),
        Decimal("0.25"),
        Method.DOCUMENT,
    )
    with pytest.raises(ValueError, match="cite"):
        apply_document_value(growth, Decimal("0.5"), "no source", [])
    with pytest.raises(ValueError, match="outside"):
        apply_document_value(growth, Decimal(50), "percent instead of a ratio", ["fact-1"])


def test_override_needs_a_reason(history: tuple) -> None:  # type: ignore[type-arg]
    h, kpis = history
    growth = next(d for d in baseline_drivers(h, kpis) if d.key is DriverKey.REVENUE_GROWTH)
    updated = apply_override(growth, Override(Decimal("0.3"), "Board plan", "cfo"))
    assert updated.method is Method.OVERRIDE
    assert updated.baseline == Decimal("0.25")
    assert updated.sources == growth.sources
    with pytest.raises(ValueError, match="reason"):
        apply_override(growth, Override(Decimal("0.3"), " ", "cfo"))


def test_one_off_investment_is_held_at_the_depreciation_level(history: tuple) -> None:  # type: ignore[type-arg]
    h, kpis = history
    investment = {d.key: d for d in baseline_drivers(h, kpis)}[DriverKey.INVESTMENT_TO_REVENUE]
    assert investment.baseline == Decimal("0.5")  # FY2026: 500 on revenue of 1,000
    assert investment.value == Decimal("0.01")  # D&A of 10 on revenue of 1,000
    assert investment.method is Method.HISTORICAL
    assert "looks one-off" in investment.rationale
    assert "depreciation_amortisation-2026" in investment.sources


def test_days_beyond_trade_terms_fall_back_to_the_prior_year_or_a_policy() -> None:
    def history(fy25_receivables: int) -> tuple:  # type: ignore[type-arg]
        figures = [*year(FY25, 800, -900, 500, -8), *year(FY26, 1000, -1100, 240, -8)]
        figures = [f for f in figures if f.line is not Line.TRADE_RECEIVABLES]
        figures += [
            Figure(Line.TRADE_RECEIVABLES, FY25, Decimal(fy25_receivables), "tr-2025"),
            Figure(Line.TRADE_RECEIVABLES, FY26, Decimal(500), "tr-2026"),  # 182 days
        ]
        h = build_historicals(figures, [FY25, FY26])
        return h, compute_kpis(h)

    prior_ok = {d.key: d for d in baseline_drivers(*history(100))}[DriverKey.DEBTOR_DAYS]
    assert prior_ok.value == Decimal(100) / 800 * 365  # FY2025: 46 days
    assert prior_ok.baseline == Decimal("182.5")
    assert prior_ok.warnings
    neither = {d.key: d for d in baseline_drivers(*history(400))}[DriverKey.DEBTOR_DAYS]
    assert neither.value == Decimal(60)
