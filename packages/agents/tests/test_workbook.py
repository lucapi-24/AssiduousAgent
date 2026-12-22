import asyncio
import json
import shutil
import subprocess
from collections.abc import Mapping
from dataclasses import replace
from datetime import date
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook, load_workbook

from agents.assumptions import AssumptionsConfig
from agents.assumptions import run_stage as run_assumptions
from agents.assumptions import stage_output as assumptions_output
from agents.facts import FactRecord, load_report
from agents.forecast import DriverInput, driver_inputs
from agents.historicals import HistoricalsResult, build_stage
from agents.historicals import stage_output as historicals_output
from agents.ingestion.schemas import CanonicalKey, Statement
from agents.scenarios import build as build_scenarios
from agents.scenarios import stage_output as scenarios_output
from agents.workbook import ModelSource, WorkbookError, base_case, build, cases_from_scenarios
from agents.workbook.source import label
from fin_engine import DriverKey, Line, Override, Target
from fin_engine.forecast import FLine, Input
from fin_engine.scenarios import ScenarioName

D = Decimal
REPORT = Path(__file__).parent / "fixtures" / "senus_annual_report_fy2026.json"
YEAR_END = date(2026, 6, 30)
Changes = Mapping[tuple[Input, str | None], Override]


def _set(value: str, reason: str = "board view") -> Override:
    return Override(D(value), reason, "user-1")


def _stored(payload: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = json.loads(json.dumps(payload))  # as kept in the database
    return result


class Plan:
    """The reviewed plan of the Senus fixture, optionally with more in its accounts."""

    def __init__(self, *, debt_and_h1: bool = False) -> None:
        self.records: list[FactRecord] = load_report(REPORT)
        accounts = {}
        if debt_and_h1:
            accounts = {(Line.BORROWINGS_CURRENT, YEAR_END): _set("60000")}
            self.records.append(self._half_year())
        self.historicals: HistoricalsResult = build_stage(self.records, overrides=accounts)
        self.assumptions = asyncio.run(
            run_assumptions(None, self.historicals, self.records, AssumptionsConfig())
        )
        self.drivers: dict[DriverKey, DriverInput] = driver_inputs(self.assumptions.drivers)

    def _half_year(self) -> FactRecord:
        annual = next(
            r
            for r in self.records
            if r.fact.canonical_key is CanonicalKey.REVENUE
            and r.fact.statement is Statement.INCOME_STATEMENT
            and r.period_end == YEAR_END
        )
        fact = annual.fact.model_copy(update={"period_end": "2025-12-31", "period_months": 6})
        return replace(annual, id=annual.document_id, fact=fact, amount=D(420_000))

    def source(
        self, base: Changes | None = None, cases: Mapping[ScenarioName, Changes] | None = None
    ) -> ModelSource:
        scenarios = build_scenarios(
            self.historicals,
            self.drivers,
            self.records,
            base_overrides=base,
            scenario_overrides=cases,
        )
        return ModelSource(
            company="Senus PLC",
            prepared_on=date(2026, 12, 22),
            historicals=_stored(historicals_output(self.historicals, self.records).payload),
            assumptions=_stored(assumptions_output(self.assumptions, self.records).payload),
            cases=cases_from_scenarios(_stored(scenarios_output(scenarios, self.records).payload)),
            documents={str(self.records[0].document_id): "Annual report FY2026"},
            people={"user-1": "Ada"},
        )


@pytest.fixture(scope="module")
def plan() -> Plan:
    return Plan()


@pytest.fixture(scope="module")
def indebted() -> Plan:
    plan = Plan(debt_and_h1=True)
    growth = plan.drivers[DriverKey.REVENUE_GROWTH]
    target = Target(D("0.5"), 2030, "Senus 2030", ())
    plan.drivers[DriverKey.REVENUE_GROWTH] = replace(growth, target=target)
    return plan


def _open(content: bytes, *, values: bool = True) -> Workbook:
    return load_workbook(BytesIO(content), data_only=values)


def _find(book: Workbook, sheet: str, name: str, *, nth: int = 0) -> int:
    rows = [r for r in range(1, book[sheet].max_row + 1) if book[sheet].cell(r, 1).value == name]
    return rows[nth]


def _formulas(book: Workbook) -> list[tuple[str, str]]:
    return [
        (sheet.title, cell.coordinate)
        for sheet in book
        for row in sheet.iter_rows()
        for cell in row
        if cell.data_type == "f"
    ]


# --- What the file holds ---------------------------------------------------------------------


def test_the_file_opens_with_the_reviewed_figures_in_it(plan: Plan) -> None:
    source = plan.source()
    book = _open(build(source))
    assert book.sheetnames == [
        "Summary",
        "Assumptions",
        "Historicals",
        "Forecast",
        "Budget",
        "Base",
        "Upside",
        "Downside",
        "Checks",
        "Sources",
    ]
    summary = book["Summary"]
    row = _find(book, "Summary", "Revenue")
    for col, case in enumerate(source.cases, start=2):
        last = case.forecast["columns"][-1]["values"]
        assert summary.cell(row, col).value == pytest.approx(float(last["revenue"]), abs=1)
        runway = summary.cell(_find(book, "Summary", "Cash runway without new funding"), col)
        assert isinstance(runway.value, float)
    assert summary.cell(_find(book, "Summary", "Model checks"), 2).value == "All checks pass"
    # Twelve budget months next to their total.
    header = [c.value for c in book["Budget"][4]]
    assert header[1:] == [
        *(f"{m} 2026" for m in ("Jul", "Aug", "Sep", "Oct", "Nov", "Dec")),
        *(f"{m} 2027" for m in ("Jan", "Feb", "Mar", "Apr", "May", "Jun")),
        "FY2027",
    ]


def test_forecast_is_made_of_formulas_and_assumptions_cite_their_page(plan: Plan) -> None:
    content = build(plan.source())
    formulas = _open(content, values=False)
    base = formulas["Base"]
    typed = [
        c.coordinate
        for row in base.iter_rows(min_row=5, min_col=3)
        for c in row
        if c.data_type == "n" and c.value is not None
    ]
    assert typed == []  # no forecast cell is a pasted number
    row = _find(formulas, "Assumptions", "Revenue growth")
    cited = formulas["Assumptions"].cell(row, 10).value
    assert isinstance(cited, str)
    assert cited.startswith("Annual report FY2026, p. ")
    upside = formulas["Assumptions"].cell(
        _find(formulas, "Assumptions", "Revenue growth", nth=1), 3
    )
    assert str(upside.value).startswith("=MAX(")  # follows the base case


def test_base_case_alone_before_the_scenarios_run(plan: Plan) -> None:
    full = plan.source()
    source = replace(full, cases=base_case(full.base.forecast))
    book = _open(build(source))
    assert "Base" in book.sheetnames
    assert "Upside" not in book.sheetnames


@pytest.mark.parametrize(
    "changes",
    [
        {(Input.EQUITY_FUNDING_SHARE, None): _set("0"), (Input.TAX_RATE, None): _set("0.25")},
        {
            (Input.EQUITY_FUNDING_SHARE, None): _set("0.4"),
            (Input.GROSS_MARGIN, "FY2029"): _set("0.95"),
            (Input.OPEX_GROWTH, None): _set("-0.6"),  # surpluses that repay the debt
            (Input.DEBT_REPAYMENT, None): _set("25000"),
        },
        {(Input.REVENUE_GROWTH, None): _set("-0.9"), (Input.DEBTOR_DAYS, "FY2027"): _set("0")},
        {(Input.DA_TO_FIXED_ASSETS, None): _set("1"), (Input.MINIMUM_CASH, None): _set("0")},
    ],
)
def test_formulas_reproduce_the_engine(indebted: Plan, changes: Changes) -> None:
    """``build`` compares every line of every period with the plan and refuses to differ."""
    downside = {ScenarioName.DOWNSIDE: {(Input.REVENUE_GROWTH, "FY2028"): _set("0.01")}}
    book = _open(build(indebted.source(changes, downside)))
    row = _find(book, "Checks", "Failing checks")
    assert book["Checks"].cell(row, 2).value == 0


def test_a_plan_the_formulas_cannot_reproduce_is_refused(plan: Plan) -> None:
    source = plan.source()
    values = source.base.forecast["columns"][3]["values"]
    values["ebitda"] = str(D(values["ebitda"]) + 5000)
    with pytest.raises(WorkbookError, match="ebitda"):
        build(source)


def test_document_text_is_never_a_formula(plan: Plan) -> None:
    source = plan.source({(Input.TAX_RATE, None): _set("0", '=HYPERLINK("http://evil","x")')})
    for payload in (source.historicals, source.assumptions):
        for fact in payload["sources"].values():
            fact["quote"] = "=1+1"
            fact["label"] = "@SUM(A1)"
    book = _open(build(replace(source, company="=cmd()")), values=False)
    assert all(c.data_type != "f" for row in book["Sources"].iter_rows() for c in row)
    assert not any("HYPERLINK" in str(book[s][c].value) for s, c in _formulas(book))


# --- Recalculated by a real spreadsheet ------------------------------------------------------


def _recalculate(book: Workbook, folder: Path) -> Workbook:
    """Drop the stored values and let LibreOffice compute every formula."""
    folder.mkdir()
    book.save(folder / "model.xlsx")
    subprocess.run(  # noqa: S603 - fixed arguments
        [
            str(shutil.which("soffice")),
            "--headless",
            f"-env:UserInstallation={(folder / 'profile').as_uri()}",
            "--convert-to",
            "xlsx",
            "--outdir",
            str(folder / "out"),
            str(folder / "model.xlsx"),
        ],
        check=True,
        capture_output=True,
        timeout=120,
    )
    return load_workbook(folder / "out" / "model.xlsx", data_only=True)


@pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice not installed")
def test_a_spreadsheet_computes_the_same_model(indebted: Plan, tmp_path: Path) -> None:
    content = build(indebted.source())
    stored, formulas = _open(content), _open(content, values=False)
    computed = _recalculate(_open(content, values=False), tmp_path / "as_exported")
    for sheet, cell in _formulas(formulas):
        expected, found = stored[sheet][cell].value, computed[sheet][cell].value
        if isinstance(expected, str):
            assert found == expected, f"{sheet}!{cell}"
        else:
            assert found == pytest.approx(expected, rel=1e-6, abs=1e-6), f"{sheet}!{cell}"

    # Typing new inputs in the file gives what the app gives for the same overrides.
    changes = {
        Input.OPEX_GROWTH: "-0.4",
        Input.EQUITY_FUNDING_SHARE: "0.3",
        Input.DEBTOR_DAYS: "20",
    }
    edited = _open(content, values=False)
    for key, value in changes.items():
        row = _find(edited, "Assumptions", label(key.value))
        for col in range(3, 8):
            edited["Assumptions"].cell(row, col).value = float(value)
    edited["Summary"]["B4"] = "Downside"
    computed = _recalculate(edited, tmp_path / "edited")
    expected_plan = indebted.source({(k, None): _set(v) for k, v in changes.items()})
    for case in expected_plan.cases:
        for name in (FLine.REVENUE, FLine.NET_INCOME, FLine.TOTAL_EQUITY, FLine.FUNDING_FACILITY):
            row = _find(computed, case.label, label(name.value))
            for col, period in enumerate(case.forecast["columns"][1:], start=3):
                found = computed[case.label].cell(row, col).value
                assert found == pytest.approx(float(period["values"][name.value]), abs=1)
    shown = computed["Forecast"].cell(_find(computed, "Forecast", "Revenue"), 7).value
    downside = expected_plan.cases[2].forecast["columns"][-1]["values"]["revenue"]
    assert shown == pytest.approx(float(downside), abs=1)
    checks = computed["Checks"]
    assert checks.cell(_find(computed, "Checks", "Failing checks"), 2).value == 0
