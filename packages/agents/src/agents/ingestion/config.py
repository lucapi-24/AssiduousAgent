"""Tunable settings for the ingestion steps (models, batch sizes, limits)."""

from dataclasses import dataclass

from agents.llm import Effort
from agents.providers import DEFAULT_CONCURRENCY, DEFAULT_MODELS, Provider


@dataclass(frozen=True, slots=True)
class IngestionConfig:
    fast_model: str = DEFAULT_MODELS["gemini"].fast  # classification and page triage
    strong_model: str = DEFAULT_MODELS["gemini"].strong  # extraction
    classify_pages: int = 4  # pages shown to the classifier
    snippet_chars: int = 700  # characters per page shown to the triage step
    pages_per_batch: int = 4  # pages per extraction call
    max_concurrency: int = 4  # parallel extraction calls per document
    extract_effort: Effort = "medium"
    page_image_dpi: int = 150  # rendering of scanned pages for vision

    @classmethod
    def for_provider(
        cls, provider: Provider, *, fast_model: str | None = None, strong_model: str | None = None
    ) -> "IngestionConfig":
        models = DEFAULT_MODELS[provider]
        return cls(
            fast_model=fast_model or models.fast,
            strong_model=strong_model or models.strong,
            max_concurrency=DEFAULT_CONCURRENCY[provider],
        )
