"""Score an ingestion report against a gold set (see ``agents.ingestion.evaluation``).

    uv run python -m agents.ingestion.evaluate \\
        packages/agents/tests/fixtures/gold/senus_annual_report_fy2026.json senus.json
"""

import argparse
import json
from pathlib import Path

from agents.ingestion.evaluation import Outcome, evaluate_files


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m agents.ingestion.evaluate")
    parser.add_argument("gold", type=Path)
    parser.add_argument("report", type=Path, help="Report of python -m agents.ingestion --out")
    parser.add_argument("--json", action="store_true", help="Print the summary as JSON only")
    args = parser.parse_args()

    result = evaluate_files(args.gold, args.report)
    summary = result.summary()
    if args.json:
        print(json.dumps(summary))
        return
    print(
        f"Accuracy {summary['accuracy']:.1%} ({summary['correct']}/{summary['gold_values']} "
        f"values), canonical keys {summary['key_accuracy']:.1%}"
    )
    for outcome in (Outcome.WRONG_PERIOD, Outcome.WRONG_VALUE, Outcome.MISSING):
        for m in (m for m in result.matches if m.outcome is outcome):
            got = (
                f" got {m.found.amount} for {m.found.period_end} ({m.found.label!r})"
                if m.found
                else ""
            )
            print(
                f"  {outcome.value:12} p{m.gold.page} {m.gold.label!r} {m.gold.period_end} "
                f"= {m.gold.value}{got}"
            )
    for m in result.matches:
        if m.key_ok is False and m.found is not None:
            print(
                f"  {'key':12} p{m.gold.page} {m.gold.label!r}: {m.found.canonical_key}, "
                f"expected {' or '.join(m.gold.keys)}"
            )
    if result.extra:
        print(f"  {len(result.extra)} extra facts on these pages (not in the gold set)")


if __name__ == "__main__":
    main()
