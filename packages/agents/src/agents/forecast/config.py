"""Settings for the forecast commentary call."""

from dataclasses import dataclass

from agents.llm import Effort
from agents.providers import DEFAULT_MODELS, Provider


@dataclass(frozen=True, slots=True)
class ForecastConfig:
    model: str = DEFAULT_MODELS["gemini"].strong
    effort: Effort = "low"
    max_tokens: int = 8000  # includes thinking tokens on Gemini
    max_points: int = 6
    retries_on_invalid: int = 1  # times invalid points are sent back with the errors

    @classmethod
    def for_provider(cls, provider: Provider, *, model: str | None = None) -> "ForecastConfig":
        return cls(model=model or DEFAULT_MODELS[provider].strong)
