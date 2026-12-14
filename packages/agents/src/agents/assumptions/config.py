"""Settings for the driver review call."""

from dataclasses import dataclass

from agents.llm import Effort
from agents.providers import DEFAULT_MODELS, Provider


@dataclass(frozen=True, slots=True)
class AssumptionsConfig:
    model: str = DEFAULT_MODELS["gemini"].strong
    effort: Effort = "medium"
    max_tokens: int = 16000  # includes thinking tokens on Gemini
    max_evidence: int = 150  # evidence facts shown to the model
    retries_on_invalid: int = 1  # times invalid proposals are sent back with the errors

    @classmethod
    def for_provider(cls, provider: Provider, *, model: str | None = None) -> "AssumptionsConfig":
        return cls(model=model or DEFAULT_MODELS[provider].strong)
