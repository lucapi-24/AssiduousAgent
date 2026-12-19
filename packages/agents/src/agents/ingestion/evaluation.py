"""Measure an extraction against a hand-verified gold set.

A gold set lists, per statement page, every printed row with its value in each period column.
``evaluate`` matches extracted facts to it by page, label and period, and tells apart the ways
an extraction goes wrong: a wrong number, the right number in the wrong period (a column
mistake) and a row that was not extracted. Run it after any change to prompts, models or
parsing to know whether extraction got better, instead of judging by eye:

    uv run python -m agents.ingestion.evaluate gold.json senus.json
"""

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from pathlib import Path
from typing import Any

from agents.ingestion.layout import line_score
from docproc import Scale
from docproc.numbers import SCALE_FACTOR

LABEL_MATCH = 0.6  # minimum line_score between the gold label and the extracted one
STRICT_LABEL_MATCH = 0.9


@dataclass(frozen=True, slots=True)
class GoldValue:
    statement: str
    page: int
    label: str
    keys: tuple[str, ...]  # acceptable canonical keys
    period_end: str
    period_months: int
    value: Decimal  # in units


@dataclass(frozen=True, slots=True)
class Candidate:
    """An extracted numeric fact, as found in an ingestion report."""

    index: int
    page: int
    label: str
    canonical_key: str
    period_end: str | None
    amount: Decimal


class Outcome(StrEnum):
    CORRECT = "correct"
    WRONG_PERIOD = "wrong_period"  # right row and number, wrong column/date
    WRONG_VALUE = "wrong_value"
    MISSING = "missing"


@dataclass(frozen=True, slots=True)
class Match:
    gold: GoldValue
    outcome: Outcome
    found: Candidate | None = None

    @property
    def key_ok(self) -> bool | None:
        return None if self.found is None else self.found.canonical_key in self.gold.keys


@dataclass
class Evaluation:
    matches: list[Match]
    extra: list[Candidate] = field(default_factory=list)  # on gold pages, matching no row

    def count(self, outcome: Outcome) -> int:
        return sum(m.outcome is outcome for m in self.matches)

    @property
    def accuracy(self) -> float:
        return self.count(Outcome.CORRECT) / len(self.matches) if self.matches else 0.0

    @property
    def key_accuracy(self) -> float:
        judged = [m.key_ok for m in self.matches if m.outcome is Outcome.CORRECT]
        return sum(bool(k) for k in judged) / len(judged) if judged else 0.0

    def summary(self) -> dict[str, Any]:
        return {
            "gold_values": len(self.matches),
            "accuracy": round(self.accuracy, 4),
            "key_accuracy": round(self.key_accuracy, 4),
            **{o.value: self.count(o) for o in Outcome},
            "extra_facts": len(self.extra),
        }


def load_gold(path: Path) -> list[GoldValue]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [
        GoldValue(
            statement=block["statement"],
            page=block["page"],
            label=row["label"],
            keys=tuple(row["keys"]),
            period_end=period,
            period_months=row["period_months"],
            value=Decimal(value),
        )
        for block in raw["statements"]
        for row in block["rows"]
        for period, value in row["values"].items()
    ]


def candidates_from_report(report: Mapping[str, Any]) -> list[Candidate]:
    """Numeric facts of a ``python -m agents.ingestion --out`` report."""
    found = []
    for index, item in enumerate(report.get("facts", [])):
        amount = _amount(item)
        if amount is None or item.get("kind") == "narrative":
            continue
        found.append(
            Candidate(
                index=index,
                page=int(item["page_number"]),
                label=str(item.get("label", "")),
                canonical_key=str(item.get("canonical_key", "")),
                period_end=item.get("period_end"),
                amount=amount,
            )
        )
    return found


def _amount(item: Mapping[str, Any]) -> Decimal | None:
    for raw in (item.get("amount"), None):
        if isinstance(raw, str) and raw not in {"", "None"}:
            return Decimal(raw)
    value = item.get("value")
    if not value:
        return None
    try:
        return Decimal(str(value).replace(",", "")) * SCALE_FACTOR[Scale(item["scale"])]
    except (InvalidOperation, KeyError, ValueError):
        return None


def evaluate(gold: Sequence[GoldValue], found: Iterable[Candidate]) -> Evaluation:
    pool = list(found)
    by_index = {c.index: c for c in pool}
    # Label similarity of every gold value with every fact on its page.
    scores: dict[tuple[int, int], float] = {}
    for i, g in enumerate(gold):
        for c in pool:
            if c.page == g.page and (score := line_score(g.label, c.label)) >= LABEL_MATCH:
                scores[i, c.index] = score
    used: set[int] = set()
    results: dict[int, Match] = {}

    def candidates(i: int, floor: float) -> list[Candidate]:
        pairs = [(s, j) for (gi, j), s in scores.items() if gi == i and s >= floor]
        return [by_index[j] for s, j in sorted(pairs, key=lambda p: (-p[0], p[1])) if j not in used]

    def settle(i: int, outcome: Outcome, c: Candidate) -> None:
        results[i] = Match(gold[i], outcome, c)
        used.add(c.index)

    # Near-identical labels first ("... at beginning of year" vs "... at end of year" differ
    # by one word), then looser ones for OCR-garbled or reworded labels. Within each, exact
    # matches before near misses, so a repeated label pairs with the row that has its number.
    for floor in (STRICT_LABEL_MATCH, LABEL_MATCH):
        for i, g in enumerate(gold):
            if i not in results:
                hit = next(
                    (
                        c
                        for c in candidates(i, floor)
                        if c.period_end == g.period_end and c.amount == g.value
                    ),
                    None,
                )
                if hit is not None:
                    settle(i, Outcome.CORRECT, hit)
        for i, g in enumerate(gold):
            if i in results:
                continue
            rows = candidates(i, floor)
            misdated = next((c for c in rows if c.amount == g.value), None)
            wrong = next((c for c in rows if c.period_end == g.period_end), None)
            if misdated is not None:
                settle(i, Outcome.WRONG_PERIOD, misdated)
            elif wrong is not None:
                settle(i, Outcome.WRONG_VALUE, wrong)
    for i, g in enumerate(gold):
        results.setdefault(i, Match(g, Outcome.MISSING))

    pages = {g.page for g in gold}
    extra = [c for c in pool if c.page in pages and c.index not in used]
    return Evaluation([results[i] for i in range(len(gold))], extra)


def evaluate_files(gold_path: Path, report_path: Path) -> Evaluation:
    report = json.loads(report_path.read_text(encoding="utf-8"))
    return evaluate(load_gold(gold_path), candidates_from_report(report))
