"""Tunable settings for the ingestion steps (models, batch sizes, limits)."""

from dataclasses import dataclass

from agents.llm import Effort


@dataclass(frozen=True, slots=True)
class IngestionConfig:
    fast_model: str = "claude-haiku-5-5"  # classification and page triage
    strong_model: str = "claude-opus-5-5"  # extraction
    classify_pages: int = 4  # pages shown to the classifier
    snippet_chars: int = 700  # characters per page shown to the triage step
    pages_per_batch: int = 4  # pages per extraction call
    max_concurrency: int = 4  # parallel extraction calls per document
    extract_effort: Effort = "medium"
    page_image_dpi: int = 150  # rendering of scanned pages for vision
