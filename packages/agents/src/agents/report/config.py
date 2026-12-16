"""Settings for the board report narrative call."""

from dataclasses import dataclass

from agents.llm import Effort
from agents.providers import DEFAULT_MODELS, Provider


@dataclass(frozen=True, slots=True)
class ReportConfig:
    model: str = DEFAULT_MODELS["gemini"].strong
    effort: Effort = "low"
    max_tokens: int = 8000  # includes thinking tokens on Gemini
    max_points: int = 3  # per section; the slides have room for about three
    max_point_chars: int = 260
    retries_on_invalid: int = 1

    @classmethod
    def for_provider(cls, provider: Provider, *, model: str | None = None) -> "ReportConfig":
        return cls(model=model or DEFAULT_MODELS[provider].strong)
