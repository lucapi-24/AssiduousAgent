"""Run ingestion on a local PDF with a real model and print the result as JSON.

    uv run python -m agents.ingestion path/to/file.pdf --out result.json
    uv run python -m agents.ingestion file.pdf --provider anthropic

Credentials: ``GEMINI_API_KEY`` (free key from Google AI Studio) for Gemini, or
``ANTHROPIC_API_KEY`` / ``ant auth login`` for Claude. Useful to tune prompts against the
sample documents without the web app.
"""

import argparse
import asyncio
import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

from agents.ingestion import IngestionConfig, ingest_document
from agents.providers import Provider, build_llm


async def _run(pdf: bytes, provider: Provider, *, force: bool) -> dict[str, Any]:
    async def show(kind: str, payload: dict[str, Any]) -> None:
        print(f"[{kind}] {json.dumps(payload, default=str)[:300]}")

    result = await ingest_document(
        pdf,
        build_llm(provider, None),  # each SDK reads its own key from the environment
        IngestionConfig.for_provider(provider),
        show,
        force_relevant=force,
    )
    return {
        "classification": result.classification.model_dump(mode="json"),
        "discarded": result.discarded,
        "facts": [
            {**vf.fact.model_dump(mode="json"), "status": vf.status.value, "amount": str(vf.amount)}
            for vf in result.facts
        ],
        "checks": [{**asdict(c), "difference": str(c.difference)} for c in result.checks],
        "usage": [asdict(u) for u in result.usage],
    }


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m agents.ingestion")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument(
        "--force", action="store_true", help="Extract even if classified irrelevant"
    )
    parser.add_argument("--provider", choices=["gemini", "anthropic"], default="gemini")
    args = parser.parse_args()
    report = asyncio.run(_run(args.pdf.read_bytes(), args.provider, force=args.force))
    if args.out:
        args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Wrote {args.out}")


if __name__ == "__main__":
    main()
