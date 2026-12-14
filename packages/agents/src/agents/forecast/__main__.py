"""Build the 5-year forecast and monthly budget from ingestion reports and print them.

    uv run python -m agents.forecast senus.json --plan senus_plan.json --out forecast.json
    uv run python -m agents.forecast senus.json --no-llm

Drivers come from ``--plan`` (the output of ``python -m agents.assumptions --out``) or, without
it, from the assumptions stage run here. The commentary calls the configured provider
(``GEMINI_API_KEY`` by default) unless ``--no-llm``; answers are cached under ``.cache/``.
"""

import argparse
import asyncio
import json
import logging
from decimal import Decimal
from pathlib import Path
from typing import Any

from agents import historicals as hist_stage
from agents.assumptions import AssumptionsConfig
from agents.assumptions import run_stage as run_assumptions
from agents.cache import CachedLLM
from agents.facts import FactRecord, load_reports
from agents.forecast import DriverInput, ForecastConfig, run_stage, stage_output
from agents.llm import StructuredLLM
from agents.providers import Provider, build_llm
from fin_engine import DriverKey
from fin_engine.forecast import FLine, Forecast, ForecastPeriod, Statement, lines_of

CACHE_DIR = Path(".cache/forecast")


def _row(line: FLine, periods: list[ForecastPeriod], width: int) -> str:
    cells = "".join(
        f"{p.values[line]:>{width},.0f}" if line in p.values else " " * width for p in periods
    )
    return f"{line.value:30}{cells}"


def _print(forecast: Forecast, currency: str | None) -> None:
    columns = [forecast.actual, *forecast.years]
    print(f"\nForecast ({currency or 'currency unknown'}); {forecast.actual.label} is actual")
    print(f"{'':30}" + "".join(f"{p.label:>14}" for p in columns))
    for statement in Statement:
        print(f"-- {statement.value}")
        for line in lines_of(statement):
            print(_row(line, columns, 14))
    print(f"\nBudget {forecast.years[0].label}")
    print(f"{'':30}" + "".join(f"{p.label[:3]:>11}" for p in forecast.months))
    for line in (
        FLine.REVENUE,
        FLine.EBITDA,
        FLine.NET_INCOME,
        FLine.FREE_CASH_FLOW,
        FLine.CASH,
        FLine.FUNDING_FACILITY,
    ):
        print(_row(line, list(forecast.months), 11))
    checks = forecast.checks
    print(f"\nChecks: {sum(c.passed for c in checks)}/{len(checks)} passed")
    for c in checks:
        if not c.passed:
            print(f"  FAILED {c.name}: {c.detail} ({c.difference})")
    print(f"Funding: {forecast.funding}")


def _plan_drivers(path: Path) -> dict[DriverKey, DriverInput]:
    plan: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return {
        DriverKey(d["key"]): DriverInput(Decimal(d["value"]), d["method"])
        for d in plan["assumptions"]["payload"]["drivers"]
    }


async def _run(records: list[FactRecord], args: argparse.Namespace) -> dict[str, Any]:
    historicals = hist_stage.build_stage(records)
    llm: StructuredLLM | None = None
    if not args.no_llm:
        provider: Provider = args.provider
        llm = build_llm(provider, None)
        if not args.no_cache:
            llm = CachedLLM(llm, CACHE_DIR / "llm")
    if args.plan:
        drivers = _plan_drivers(args.plan)
    else:
        config = AssumptionsConfig.for_provider(args.provider, model=args.model)
        assumptions = await run_assumptions(llm, historicals, records, config)
        drivers = {d.key: DriverInput(d.value, d.method.value) for d in assumptions.drivers}
    result = await run_stage(
        llm,
        historicals,
        drivers,
        records,
        config=ForecastConfig.for_provider(args.provider, model=args.model),
    )
    _print(result.forecast, result.currency)
    for note in result.notes:
        print(f"  ! {note}")
    for point in result.commentary:
        print(f"  * {point}")
    for error in result.rejected:
        print(f"  dropped: {error}")
    return stage_output(result, records).model_dump(mode="json")


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m agents.forecast")
    parser.add_argument("reports", type=Path, nargs="+", help="Ingestion reports (JSON)")
    parser.add_argument("--plan", type=Path, help="Drivers from python -m agents.assumptions")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--no-llm", action="store_true", help="No model calls")
    parser.add_argument("--provider", choices=["gemini", "anthropic"], default="gemini")
    parser.add_argument("--model", help="Model for the model calls")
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
