"""What the workbook is built from: the stage outputs as stored, read once."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from agents.report.content import INPUT_LABELS

D = Decimal


@dataclass(frozen=True)
class Case:
    name: str
    label: str
    forecast: Mapping[str, Any]
    adjustments: Mapping[str, Mapping[str, Any]]  # by input key

    @property
    def years(self) -> list[str]:
        return [c["label"] for c in self.forecast["columns"][1:]]

    @property
    def inputs(self) -> Sequence[Mapping[str, Any]]:
        inputs: Sequence[Mapping[str, Any]] = self.forecast["inputs"]
        return inputs


@dataclass(frozen=True)
class ModelSource:
    """The plan to export. ``cases`` holds the base alone until the scenarios have run."""

    company: str
    prepared_on: date
    historicals: Mapping[str, Any]
    assumptions: Mapping[str, Any]
    cases: Sequence[Case]
    documents: Mapping[str, str] = field(default_factory=dict)  # document id → name
    people: Mapping[str, str] = field(default_factory=dict)  # user id → name

    @property
    def base(self) -> Case:
        return self.cases[0]

    @property
    def currency(self) -> str:
        return self.base.forecast.get("currency") or self.historicals.get("currency") or ""

    def facts(self) -> dict[str, Mapping[str, Any]]:
        """Every cited fact, by id."""
        found: dict[str, Mapping[str, Any]] = {}
        for payload in (self.historicals, self.assumptions, self.base.forecast):
            found |= payload.get("sources") or {}
        return found

    def drivers(self) -> dict[str, Mapping[str, Any]]:
        return {d["key"]: d for d in self.assumptions.get("drivers", [])}

    def document(self, fact: Mapping[str, Any]) -> str:
        return self.documents.get(str(fact.get("document_id")), "Company documents")

    def cite(self, ids: Sequence[str]) -> str:
        """Documents and pages behind a figure: "Annual report FY2026, p. 11, 22"."""
        facts = self.facts()
        pages: dict[str, list[str]] = {}
        for fact in (facts[i] for i in ids if i in facts):
            found = pages.setdefault(self.document(fact), [])
            page = str(fact.get("page") or "")
            if page and page not in found:
                found.append(page)
        return "; ".join(
            f"{document}, p. {', '.join(found)}" if found else document
            for document, found in pages.items()
        )

    def person(self, author: str) -> str:
        return self.people.get(author, "a reviewer")


def cases_from_scenarios(
    scenarios: Mapping[str, Any],
) -> list[Case]:
    return [
        Case(
            s["name"],
            s["label"],
            {**s["forecast"], "sources": scenarios.get("sources", {})},
            {a["input"]: a for a in s.get("adjustments", [])},
        )
        for s in scenarios["scenarios"]
    ]


def base_case(forecast: Mapping[str, Any]) -> list[Case]:
    return [Case("base", "Base", forecast, {})]


_LINE_LABELS = {
    "ebitda": "EBITDA",
    "cf_net_income": "Net income",
    "cf_depreciation_amortisation": "Depreciation and amortisation",
    "depreciation_amortisation": "Depreciation and amortisation",
    "operating_costs": "Operating costs (excl. D&A)",
    "property_plant_equipment": "Property, plant and equipment",
    "cash_before_funding": "Cash before new funding",
    "funding_facility": "New debt facility",
    "funding_drawn": "New debt drawn (repaid)",
    "new_equity": "New equity (cumulative)",
    "equity_raised": "New equity raised",
    "repayment_borrowings": "Repayment of borrowings",
}


def label(key: str) -> str:
    """The name a CFO reads for a line, an input or a KPI."""
    if key in INPUT_LABELS:
        return INPUT_LABELS[key]
    return _LINE_LABELS.get(key) or key.replace("_", " ").capitalize()
