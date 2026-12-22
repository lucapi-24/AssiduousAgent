"""Build the board deck from ingestion reports, running the earlier stages without review.

    uv run python -m agents.report senus.json --plan senus_plan.json --company "Senus PLC" \\
        --out senus_board_report.pptx
    uv run python -m agents.report senus.json --company "Senus PLC" --no-llm

Drivers come from ``--plan`` (``python -m agents.assumptions --out``) or are computed here. The
narrative calls the configured provider (``GEMINI_API_KEY`` by default) unless ``--no-llm``;
answers are cached under ``.cache/``. In the app the deck is built from approved stages instead.
"""

import argparse
import asyncio
import json
import logging
from datetime import UTC, datetime
from pathlib import Path

from agents import historicals as hist_stage
from agents.assumptions import AssumptionsConfig
from agents.assumptions import run_stage as run_assumptions
from agents.assumptions import stage_output as assumptions_output
from agents.cache import CachedLLM
from agents.facts import load_reports
from agents.forecast import ForecastConfig, driver_inputs
from agents.forecast.__main__ import _plan_drivers
from agents.llm import StructuredLLM
from agents.providers import Provider, build_llm
from agents.report import ApprovedPlan, ReportConfig, render, run_stage, stage_output
from agents.report.content import document_label
from agents.report.spec import Deck
from agents.scenarios import run_stage as run_scenarios
from agents.scenarios import stage_output as scenarios_output

CACHE_DIR = Path(".cache/report")


async def _run(args: argparse.Namespace) -> Deck:
    records = load_reports(args.reports)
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
        assumptions = await run_assumptions(
            llm,
            historicals,
            records,
            AssumptionsConfig.for_provider(args.provider, model=args.model),
        )
        drivers = driver_inputs(assumptions.drivers)
    scenarios = await run_scenarios(
        llm,
        historicals,
        drivers,
        records,
        config=ForecastConfig.for_provider(args.provider, model=args.model),
    )
    approved_drivers = (
        json.loads(args.plan.read_text(encoding="utf-8"))["assumptions"]["payload"]
        if args.plan
        else assumptions_output(assumptions, records).payload
    )
    plan = ApprovedPlan(
        company=args.company,
        historicals=hist_stage.stage_output(historicals, records).payload,
        assumptions=approved_drivers,
        scenarios=scenarios_output(scenarios, records).payload,
        prepared_on=datetime.now(UTC).date(),
        documents=_document_names(args.reports),
    )
    result = await run_stage(llm, plan, ReportConfig.for_provider(args.provider, model=args.model))
    output = stage_output(result)
    for check in output.payload["checks"]:
        print(f"{'ok ' if check['passed'] else 'FAILED'} {check['name']}: {check['detail']}")
    print(f"Narrative: {result.origins}")
    for warning in output.warnings:
        print(f"  ! {warning}")
    return result.deck


def _document_names(paths: list[Path]) -> dict[str, str]:
    """Document id → readable name (type and period of the report, else its file name)."""
    names = {}
    for path in paths:
        for record in load_reports([path])[:1]:
            names[str(record.document_id)] = document_label(
                record.document_type.value, record.document_period_end, path.name
            )
    return names


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m agents.report")
    parser.add_argument("reports", type=Path, nargs="+", help="Ingestion reports (JSON)")
    parser.add_argument("--company", required=True, help="Company name shown on the slides")
    parser.add_argument("--plan", type=Path, help="Drivers from python -m agents.assumptions")
    parser.add_argument("--out", type=Path, default=Path("board_report.pptx"))
    parser.add_argument("--no-llm", action="store_true", help="No model calls")
    parser.add_argument("--provider", choices=["gemini", "anthropic"], default="gemini")
    parser.add_argument("--model", help="Model for the model calls")
    parser.add_argument("--no-cache", action="store_true", help="Ignore and do not write .cache/")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    for noisy in ("httpx", "httpx2", "google_genai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    deck = asyncio.run(_run(args))
    args.out.write_bytes(render(deck))
    print(f"\nWrote {args.out} ({len(deck.slides)} slides)")


if __name__ == "__main__":
    main()
