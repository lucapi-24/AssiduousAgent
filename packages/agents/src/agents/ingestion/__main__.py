"""Run ingestion on a local PDF with a real model and print the result as JSON.

    uv run python -m agents.ingestion path/to/file.pdf --out result.json
    uv run python -m agents.ingestion file.pdf --provider anthropic

Credentials: ``GEMINI_API_KEY`` (free key from Google AI Studio) for Gemini, or
``ANTHROPIC_API_KEY`` / ``ant auth login`` for Claude. Useful to tune prompts against the
sample documents without the web app.

Re-runs are cheap: the OCR of each PDF and every model answer are cached under ``.cache/``
(keyed by content hash), so only what changed is recomputed. ``--no-cache`` disables it.
"""

import argparse
import asyncio
import hashlib
import json
import logging
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from agents.cache import CachedLLM
from agents.ingestion import IngestionConfig, ingest_document
from agents.llm import StructuredLLM
from agents.providers import GEMINI_DEFAULT_RPM, Provider, build_llm
from docproc import PageContent, Word

CACHE_DIR = Path(".cache/ingestion")


def _load_pages(path: Path) -> list[PageContent] | None:
    if not path.is_file():
        return None
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [
        PageContent(
            **{
                **p,
                "ocr_alternatives": tuple(p["ocr_alternatives"]),
                "words": tuple(Word(**w) for w in p.get("words", [])),
            }
        )
        for p in raw
    ]


def _save_pages(path: Path, pages: list[PageContent]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([asdict(p) for p in pages]), encoding="utf-8")


async def _run(pdf: bytes, args: argparse.Namespace) -> dict[str, Any]:
    provider: Provider = args.provider
    started = time.monotonic()

    async def show(kind: str, payload: dict[str, Any]) -> None:
        elapsed = time.monotonic() - started
        print(f"[{elapsed:6.1f}s] [{kind}] {json.dumps(payload, default=str)[:300]}")

    # Each SDK reads its key from the environment.
    llm: StructuredLLM = build_llm(
        provider, None, fallback_model=args.fallback_model, requests_per_minute=args.rpm
    )
    pages = None
    # v2: pages carry word positions; older cache entries are ignored and redone.
    pages_path = CACHE_DIR / "pages" / f"v2-{hashlib.sha256(pdf).hexdigest()}.json"
    if not args.no_cache:
        llm = CachedLLM(llm, CACHE_DIR / "llm")
        pages = _load_pages(pages_path)
        if pages is not None:
            print(f"Using cached OCR from {pages_path}")

    config = IngestionConfig.for_provider(
        provider,
        fast_model=args.fast_model,
        strong_model=args.strong_model,
        max_concurrency=args.concurrency,
        extract_effort=args.effort,
    )
    result = await ingest_document(pdf, llm, config, show, force_relevant=args.force, pages=pages)
    if not args.no_cache:
        _save_pages(pages_path, result.pages)
    return {
        "classification": result.classification.model_dump(mode="json"),
        "discarded": result.discarded,
        "facts": [
            {**vf.fact.model_dump(mode="json"), "status": vf.status.value, "amount": str(vf.amount)}
            for vf in result.facts
        ],
        "checks": [{**asdict(c), "difference": str(c.difference)} for c in result.checks],
        "usage": [asdict(u) for u in result.usage],
        "seconds": round(time.monotonic() - started, 1),
    }


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m agents.ingestion")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument(
        "--force", action="store_true", help="Extract even if classified irrelevant"
    )
    parser.add_argument("--provider", choices=["gemini", "anthropic"], default="gemini")
    parser.add_argument("--concurrency", type=int, help="Parallel extraction calls")
    parser.add_argument(
        "--effort", choices=["low", "medium", "high"], help="Reasoning effort for extraction"
    )
    parser.add_argument("--fast-model", help="Model for classification and page triage")
    parser.add_argument("--strong-model", help="Model for extraction")
    parser.add_argument("--fallback-model", help="Gemini model used when the main one is busy")
    parser.add_argument(
        "--rpm",
        type=int,
        default=GEMINI_DEFAULT_RPM,
        help=f"Gemini requests per minute per model (default {GEMINI_DEFAULT_RPM})",
    )
    parser.add_argument("--no-cache", action="store_true", help="Ignore and do not write .cache/")
    parser.add_argument("-v", "--verbose", action="store_true", help="Log HTTP requests too")
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    if not args.verbose:
        for noisy in ("httpx", "httpx2", "google_genai", "pdfminer"):
            logging.getLogger(noisy).setLevel(logging.WARNING)
    report = asyncio.run(_run(args.pdf.read_bytes(), args))
    print(f"Done in {report['seconds']}s: {len(report['facts'])} facts")
    if args.out:
        args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Wrote {args.out}")


if __name__ == "__main__":
    main()
