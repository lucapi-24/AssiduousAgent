from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from fin_engine import (
    DriverKey,
    Figure,
    FiscalYear,
    Line,
    Override,
    Severity,
    build_historicals,
)
from fin_engine.forecast import (
    FLine,
    ForecastError,
    Input,
    InputOrigin,
    allocate,
    build_forecast,
    forecast_year_ends,
    month_ends,
    month_label,
    monthly_weights,
    resolve_inputs,
)
from fin_engine.testing import SMALL_COMPANY_DRIVERS, small_company_year

FY26 = date(2026, 6, 30)
D = Decimal
last_year = small_company_year
DRIVERS = SMALL_COMPANY_DRIVERS


def forecast(drivers=DRIVERS, year: FiscalYear | None = None, **kwargs):  # type: ignore[no-untyped-def]
    actual = year or last_year()
    inputs, issues = resolve_inputs(actual, drivers, **kwargs)
    return build_forecast(actual, inputs), issues


def test_calendar() -> None:
    assert forecast_year_ends(FY26, 2) == [date(2027, 6, 30), date(2028, 6, 30)]
    months = month_ends(FY26)
    assert months[0] == date(2026, 7, 31)
    assert months[7] == date(2027, 2, 28)
    assert months[-1] == date(2027, 6, 30)
    assert month_label(months[0]) == "Jul 2026"


def test_weights_sum_to_one_and_allocation_is_exact() -> None:
    weights = monthly_weights(D("0.5"))
    assert abs(sum(weights) - 1) < D("1e-20")
    assert weights == sorted(weights)  # a growing business earns more later in the year
    parts = allocate(D("1000.01"), weights)
    assert sum(parts) == D("1000.01")
    split = monthly_weights(D(0), D("0.4"))
    assert abs(sum(split[:6]) - D("0.4")) < D("1e-20")


def test_the_three_statements_tie_every_year_and_month() -> None:
    result, _ = forecast()
    assert result.passed, [c for c in result.checks if not c.passed]
    assert [y.label for y in result.years] == ["FY2027", "FY2028", "FY2029", "FY2030", "FY2031"]
    assert len(result.months) == 12


def test_drivers_flow_through_the_profit_and_loss() -> None:
    result, _ = forecast()
    fy27, fy28 = result.years[0], result.years[1]
    assert fy27[FLine.REVENUE] == D(1200)
    assert fy28[FLine.REVENUE] == D(1440)
    assert fy27[FLine.COST_OF_SALES] == D(-240)
    assert result.actual[FLine.OPERATING_COSTS] == D(-700)  # admin less the D&A inside it
    assert fy27[FLine.OPERATING_COSTS] == D(-770)
    assert fy27[FLine.FINANCE_COSTS] == D(-10)
    assert abs(fy27[FLine.TAX] + D("0.25") * fy27[FLine.PROFIT_BEFORE_TAX]) < D("1e-20")
    # Investment in the last year's mix: 40% capex, 60% capitalised development.
    assert fy27[FLine.CAPEX] == D(-48)
    assert fy27[FLine.CAPITALISED_DEVELOPMENT] == D(-72)
    # Year-end working capital on the year's revenue and costs.
    assert fy28[FLine.TRADE_RECEIVABLES] == D(73) / 365 * D(1440)


def test_the_budget_adds_up_to_the_first_year() -> None:
    result, _ = forecast()
    fy27 = result.years[0]
    for line in (FLine.REVENUE, FLine.OPERATING_COSTS, FLine.NET_INCOME, FLine.CAPEX):
        assert sum(m[line] for m in result.months) == fy27[line]
    assert result.months[-1][FLine.CASH] == fy27[FLine.CASH]
    assert result.months[0][FLine.OPENING_CASH] == result.actual[FLine.CASH]
    # The year-end receivables equal the annual convention: trailing twelve months of revenue.
    assert abs(fy27[FLine.TRADE_RECEIVABLES] - D(73) / 365 * D(1200)) < D("1e-9")


def test_h1_share_shapes_the_budget() -> None:
    result, _ = forecast(h1_revenue_share=D("0.3"))
    h1 = sum(m[FLine.REVENUE] for m in result.months[:6])
    assert abs(h1 - D(360)) < D("1e-9")
    assert result.passed


DEBT = {(Input.EQUITY_FUNDING_SHARE, None): Override(D(0), "fund with debt", "cfo")}


def test_cash_shortfalls_draw_a_facility_and_set_the_runway() -> None:
    burning = {**DRIVERS, DriverKey.OPEX_GROWTH: D("0.6"), DriverKey.REVENUE_GROWTH: D(0)}
    no_buffer = {**DEBT, (Input.MINIMUM_CASH, None): Override(D(0), "no buffer", "cfo")}
    result, _ = forecast(burning, year=last_year(cash=100), overrides=no_buffer)
    assert result.passed
    funding = result.funding
    assert funding.first_funding_period is not None
    assert funding.peak_funding > 0
    assert funding.peak_funding == max(p[FLine.FUNDING_FACILITY] for p in result.years)
    assert funding.lowest_unfunded_cash == -funding.peak_funding
    assert funding.runway_months is not None
    assert 0 < funding.runway_months < 60
    assert all(p[FLine.CASH] >= 0 for p in (*result.months, *result.years))
    assert any(i.severity is Severity.WARNING and "funding" in i.message for i in result.issues)


def test_a_minimum_cash_buffer_brings_funding_forward_not_the_runway() -> None:
    burning = {**DRIVERS, DriverKey.OPEX_GROWTH: D("0.6")}
    free = {(Input.FUNDING_INTEREST_RATE, None): Override(D(0), "isolate the buffer", "cfo")}
    no_buffer = {**free, (Input.MINIMUM_CASH, None): Override(D(0), "no buffer", "cfo")}
    plain, _ = forecast(burning, overrides=no_buffer)
    buffered, _ = forecast(
        burning,
        overrides={**free, (Input.MINIMUM_CASH, None): Override(D(300), "covenant", "cfo")},
    )
    assert buffered.funding.peak_funding == plain.funding.peak_funding + 300
    # The buffer draws funding earlier; the runway (until cash would reach zero) is the same.
    assert buffered.funding.first_funding_period == "Jun 2027"
    assert plain.funding.first_funding_period == "FY2028"
    assert buffered.funding.runway_months == plain.funding.runway_months
    assert plain.funding.cash_out_period == "FY2028"
    assert all(p[FLine.CASH] >= 300 - D("1e-9") for p in buffered.years)


def test_surpluses_repay_the_facility_and_it_carries_interest() -> None:
    recovering = {**DRIVERS, DriverKey.REVENUE_GROWTH: D("1.0")}
    overrides = {
        **DEBT,
        (Input.OPEX_GROWTH, "FY2027"): Override(D("1.5"), "launch costs", "cfo"),
        (Input.FUNDING_INTEREST_RATE, None): Override(D("0.1"), "term sheet", "cfo"),
    }
    result, _ = forecast(recovering, year=last_year(cash=0), overrides=overrides)
    assert result.passed
    drawn = [y[FLine.FUNDING_DRAWN] for y in result.years]
    assert drawn[0] > 0
    assert any(d < 0 for d in drawn[1:])
    fy28 = result.years[1]
    assert fy28[FLine.FUNDING_INTEREST] == -D("0.1") * result.years[0][FLine.FUNDING_FACILITY]


def test_equity_funding_keeps_equity_positive_and_costs_no_interest() -> None:
    burning = {**DRIVERS, DriverKey.OPEX_GROWTH: D("0.6"), DriverKey.REVENUE_GROWTH: D(0)}
    year = last_year(cash=100)
    equity, issues = forecast(burning, year=year)
    debt, _ = forecast(burning, year=year, overrides=DEBT)
    assert equity.passed
    assert debt.passed
    # The default funds shortfalls with new shares: no facility, no interest.
    assert any("new equity" in i.message for i in issues)
    assert all(p[FLine.FUNDING_FACILITY] == 0 for p in equity.years)
    assert all(p[FLine.FUNDING_INTEREST] == 0 for p in equity.years)
    last = equity.years[-1]
    assert last[FLine.NEW_EQUITY] == sum(p[FLine.EQUITY_RAISED] for p in equity.years)
    assert equity.funding.equity_raised == last[FLine.NEW_EQUITY]
    assert equity.funding.peak_debt == 0
    # Same shortfall timing; debt costs interest, so it needs more and leaves less equity.
    assert equity.funding.first_funding_period == debt.funding.first_funding_period
    assert debt.funding.peak_funding > equity.funding.peak_funding
    assert last[FLine.TOTAL_EQUITY] > debt.years[-1][FLine.TOTAL_EQUITY]


def test_a_mixed_funding_split_shares_each_shortfall() -> None:
    burning = {**DRIVERS, DriverKey.OPEX_GROWTH: D("0.6"), DriverKey.REVENUE_GROWTH: D(0)}
    half = {(Input.EQUITY_FUNDING_SHARE, None): Override(D("0.5"), "half and half", "cfo")}
    result, _ = forecast(burning, year=last_year(cash=100), overrides=half)
    assert result.passed
    first = next(m for m in result.months if m[FLine.EQUITY_RAISED] > 0)
    assert first[FLine.EQUITY_RAISED] == first[FLine.FUNDING_DRAWN]
    assert result.funding.peak_funding == result.funding.peak_debt + result.funding.equity_raised


def test_overrides_for_one_year_win_over_all_years() -> None:
    overrides = {
        (Input.REVENUE_GROWTH, None): Override(D("0.3"), "new contracts", "cfo"),
        (Input.REVENUE_GROWTH, "FY2029"): Override(D("0.5"), "launch", "cfo"),
    }
    result, _ = forecast(overrides=overrides)
    growth = result.inputs.values[Input.REVENUE_GROWTH]
    assert [g.value for g in growth] == [D("0.3"), D("0.3"), D("0.5"), D("0.3"), D("0.3")]
    assert growth[2].origin is InputOrigin.OVERRIDE
    assert growth[2].note == "launch"
    assert result.years[0][FLine.REVENUE] == D(1300)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({(Input.TAX_RATE, None): Override(D(2), "typo", "cfo")}, "outside"),
        ({(Input.TAX_RATE, None): Override(D("0.2"), "  ", "cfo")}, "reason"),
        ({(Input.TAX_RATE, "FY2040"): Override(D("0.2"), "later", "cfo")}, "outside the forecast"),
    ],
)
def test_bad_overrides_are_rejected(overrides, message: str) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ValueError, match=message):
        forecast(overrides=overrides)


def test_missing_drivers_fall_back_visibly() -> None:
    result, issues = forecast({DriverKey.REVENUE_GROWTH: D("0.1")})
    inputs = result.inputs.values
    assert inputs[Input.REVENUE_GROWTH][0].origin is InputOrigin.DRIVER
    assert inputs[Input.OPEX_GROWTH][0].value == D("0.1")  # grows with revenue
    assert inputs[Input.GROSS_MARGIN][0].value == D("0.8")  # last year's margin
    assert inputs[Input.DEBTOR_DAYS][0].value == D("91.25")  # last year's days
    warned = {i.message.split(":")[0] for i in issues if i.severity is Severity.WARNING}
    assert {"opex_growth", "gross_margin", "tax_rate"} <= warned
    assert result.passed


def test_a_year_without_a_balance_sheet_cannot_start_a_forecast() -> None:
    year = build_historicals(
        [Figure(Line.REVENUE, FY26, D(100), "r"), Figure(Line.NET_INCOME, FY26, D(1), "n")],
        [FY26],
    ).years[0]
    with pytest.raises(ForecastError, match="balance sheet"):
        forecast(year=year)


ratios = st.decimals(min_value=D("-0.5"), max_value=D(2), places=3)
driver_sets = st.fixed_dictionaries(
    {
        DriverKey.REVENUE_GROWTH: ratios,
        DriverKey.OPEX_GROWTH: ratios,
        DriverKey.GROSS_MARGIN: st.decimals(min_value=D("-0.5"), max_value=D(1), places=3),
        DriverKey.INVESTMENT_TO_REVENUE: st.decimals(min_value=D(0), max_value=D(3), places=3),
        DriverKey.DA_TO_FIXED_ASSETS: st.decimals(min_value=D(0), max_value=D(1), places=3),
        DriverKey.DEBTOR_DAYS: st.decimals(min_value=D(0), max_value=D(400), places=1),
        DriverKey.CREDITOR_DAYS: st.decimals(min_value=D(0), max_value=D(200), places=1),
        DriverKey.TAX_RATE: st.decimals(min_value=D("-0.5"), max_value=D("0.6"), places=3),
    }
)


@settings(max_examples=60, deadline=None)
@given(drivers=driver_sets, cash=st.integers(min_value=0, max_value=10_000))
def test_any_drivers_give_statements_that_tie(drivers: dict[DriverKey, Decimal], cash: int) -> None:
    result, _ = forecast(drivers, year=last_year(cash=cash))
    assert result.passed, [c.detail for c in result.checks if not c.passed]
    assert all(p[FLine.CASH] >= -D("1e-9") for p in (*result.months, *result.years))


def test_defaults_keep_a_month_of_costs_and_charge_interest() -> None:
    result, issues = forecast()
    inputs = result.inputs.values
    assert inputs[Input.MINIMUM_CASH][0].value == D(79)  # (200 + 750) / 12
    assert inputs[Input.MINIMUM_CASH][0].origin is InputOrigin.DEFAULT
    assert inputs[Input.FUNDING_INTEREST_RATE][0].value == D("0.10")
    assert any("one month" in i.message for i in issues)


def test_trade_balances_beyond_terms_are_kept_flat_as_other() -> None:
    # Payables of 500 on costs of 950 are 192 days: not trade terms.
    result, _ = forecast(year=last_year(payables=500))
    assert result.passed
    kept = (D(30) / 365 * D(950)).quantize(D(1))
    assert result.actual[FLine.TRADE_PAYABLES] == kept
    assert result.actual[FLine.OTHER_PAYABLES] == 500 - kept
    assert all(y[FLine.OTHER_PAYABLES] == 500 - kept for y in result.years)
    # No invented inflow, and no payout of the whole balance in the first month.
    assert abs(result.months[0][FLine.CHANGE_IN_PAYABLES]) < 10
    assert any("beyond trade terms" in i.message for i in result.issues)


def test_a_single_capex_line_is_split_by_the_balance_sheet_mix() -> None:
    year = last_year()
    lines = {k: v for k, v in year.lines.items() if k is not Line.CAPITALISED_DEVELOPMENT}
    result, _ = forecast(year=replace(year, lines=lines))
    fy27 = result.years[0]
    investment = fy27[FLine.CAPEX] + fy27[FLine.CAPITALISED_DEVELOPMENT]
    # Intangibles are 300 of the 500 fixed assets.
    assert abs(fy27[FLine.CAPITALISED_DEVELOPMENT] - investment * D("0.6")) < D("1e-9")


def _indebted_year() -> FiscalYear:
    """The small company with 40 of its borrowings due within the year and 200 owed for an
    acquisition (retained earnings lower by the same)."""
    base = small_company_year()
    figures = [
        Figure(line, FY26, value.amount, f"{line}")
        for line, value in base.lines.items()
        if line not in {Line.RETAINED_EARNINGS, Line.TOTAL_LIABILITIES, Line.TOTAL_EQUITY}
    ]
    retained = base.value(Line.RETAINED_EARNINGS) - 240
    figures += [
        Figure(Line.BORROWINGS_CURRENT, FY26, D(40), "current"),
        Figure(Line.DEFERRED_CONSIDERATION, FY26, D(200), "deferred"),
        Figure(Line.RETAINED_EARNINGS, FY26, retained, "retained"),
    ]
    return build_historicals(figures, [FY26]).years[0]


def test_existing_borrowings_are_repaid_by_their_current_instalment() -> None:
    year = _indebted_year()
    result, issues = forecast(year=year)
    assert result.passed, [c for c in result.checks if not c.passed]
    assert result.actual[FLine.BORROWINGS] == D(140)
    # 40 a year (the part due within one year), spread over the budget months, until cleared.
    cents = D("0.01")
    assert [y[FLine.BORROWINGS].quantize(cents) for y in result.years] == [
        D(100),
        D(60),
        D(20),
        D(0),
        D(0),
    ]
    assert [y[FLine.REPAYMENT_BORROWINGS].quantize(cents) for y in result.years] == [
        D(-40),
        D(-40),
        D(-40),
        D(-20),
        D(0),
    ]
    assert abs(result.months[0][FLine.REPAYMENT_BORROWINGS] + D(40) / 12) < D("1e-20")
    assert any("Borrowings due within one year" in i.message for i in issues)
    # Deferred consideration is held, and the plan says what that assumes.
    assert all(y[FLine.DEFERRED_CONSIDERATION] == D(200) for y in result.years)
    assert any("Deferred acquisition consideration of 200" in i.message for i in result.issues)


def test_debt_repayment_can_be_overridden() -> None:
    year = _indebted_year()
    overrides = {
        (Input.DEBT_REPAYMENT, None): Override(D(140), "refinanced: bullet repayment", "a")
    }
    result, _ = forecast(year=year, overrides=overrides)
    assert result.passed
    assert result.years[0][FLine.BORROWINGS] == D(0)
