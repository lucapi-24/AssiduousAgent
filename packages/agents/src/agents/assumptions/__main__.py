"""Build historicals and drivers from ingestion reports and print them.

    uv run python -m agents.assumptions senus.json --out senus_plan.json
    uv run python -m agents.assumptions senus_ar.json senus_h1.json --no-llm

The reports are the JSON files written by ``python -m agents.ingestion --out``. Historicals
and baseline drivers need no model; the driver review calls the configured provider
(``GEMINI_API_KEY`` by default). Model answers are cached under ``.cache/`` like ingestion's.
"""

import argparse
import asyncio
import json
import logging
from decimal import Decimal
from pathlib import Path
from typing import Any

from agents import historicals as hist_stage
from agents.assumptions import AssumptionsConfig, run_stage
from agents.assumptions import stage_output as assumptions_output
from agents.cache import CachedLLM
from agents.facts import FactRecord, load_reports
from agents.llm import StructuredLLM
from agents.providers import Provider, build_llm
from fin_engine import DRIVER_SPECS, Line, Origin, Unit

CACHE_DIR = Path(".cache/assumptions")
_ORIGIN_MARK = {
    Origin.REPORTED: "",
    Origin.DERIVED: " (derived)",
    Origin.COMPUTED: " (computed)",
    Origin.PLUG: " (plug)",
    Origin.OVERRIDE: " (override)",
}


def _print_historicals(result: hist_stage.HistoricalsResult) -> None:
    years = result.historicals.years
    print(f"\nHistoricals ({result.currency or 'currency unknown'})")
    print(f"{'':30}" + "".join(f"{y.label:>24}" for y in years))
    for line in Line:
        if all(line not in y.lines for y in years):
            continue
        cells = []
        for y in years:
            v = y.lines.get(line)
            cells.append("" if v is None else f"{v.amount:,.0f}{_ORIGIN_MARK[v.origin]}")
        print(f"{line.value:30}" + "".join(f"{c:>24}" for c in cells))
    checks = result.historicals.checks
    print(f"\nChecks: {sum(c.passed for c in checks)}/{len(checks)} passed")
    for c in checks:
        if not c.passed:
            print(f"  FAILED {c.name}: {c.detail}")
    for issue in result.historicals.issues:
        print(f"  [{issue.severity.value}] {issue.period or ''} {issue.message}")


def _show(unit: Unit, value: str) -> str:
    number = Decimal(value)
    return f"{number * 100:.1f}%" if unit is Unit.RATIO else f"{number:,.0f}"


def _print_drivers(out: dict[str, Any]) -> None:
    print("\nDrivers")
    for d in out["payload"]["drivers"]:
        unit = DRIVER_SPECS[d["key"]].unit
        base = f" (baseline {_show(unit, d['baseline'])})" if d["baseline"] else ""
        print(f"  {d['key']:24} {_show(unit, d['value']):>12}  [{d['method']}]{base}")
        print(f"  {'':24} {d['rationale']}")
    for r in out["payload"]["risks"]:
        print(f"  RISK: {r['text']}")
    for w in out["warnings"]:
        print(f"  ! {w}")


async def _run(records: list[FactRecord], args: argparse.Namespace) -> dict[str, Any]:
    historicals = hist_stage.build_stage(records)
    _print_historicals(historicals)
    llm: StructuredLLM | None = None
    if not args.no_llm:
        provider: Provider = args.provider
        llm = build_llm(provider, None)
        if not args.no_cache:
            llm = CachedLLM(llm, CACHE_DIR / "llm")
    config = AssumptionsConfig.for_provider(args.provider, model=args.model)
    assumptions = await run_stage(llm, historicals, records, config)
    out = {
        "historicals": hist_stage.stage_output(historicals, records).model_dump(mode="json"),
        "assumptions": assumptions_output(assumptions, records).model_dump(mode="json"),
    }
    _print_drivers(out["assumptions"])
    return out


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m agents.assumptions")
    parser.add_argument("reports", type=Path, nargs="+", help="Ingestion reports (JSON)")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--no-llm", action="store_true", help="Baseline drivers only")
    parser.add_argument("--provider", choices=["gemini", "anthropic"], default="gemini")
    parser.add_argument("--model", help="Model for the driver review")
    parser.add_argument("--no-cache", action="store_true", help="Ignore and do not write .cache/")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    for noisy in ("httpx", "httpx2", "google_genai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    out = asyncio.run(_run(load_reports(args.reports), args))
    if args.out:
        args.out.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nWrote {args.out}")


if __name__ == "__main__":
    main()
