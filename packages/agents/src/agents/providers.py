"""Choose the LLM provider by configuration. Agents only see ``StructuredLLM``."""

from dataclasses import dataclass
from typing import Literal

from agents.llm import StructuredLLM

Provider = Literal["gemini", "anthropic"]


@dataclass(frozen=True, slots=True)
class ModelPair:
    fast: str  # classification and page triage
    strong: str  # extraction


DEFAULT_MODELS: dict[Provider, ModelPair] = {
    # Both on the Gemini API free tier (Google AI Studio key).
    "gemini": ModelPair(fast="gemini-3.8-flash", strong="gemini-3.8-flash"),
    "anthropic": ModelPair(fast="claude-haiku-5-5", strong="claude-opus-5-5"),
}
# Parallel extraction calls per document; free tiers have low per-minute quotas.
DEFAULT_CONCURRENCY: dict[Provider, int] = {"gemini": 2, "anthropic": 4}


def build_llm(provider: Provider, api_key: str | None) -> StructuredLLM:
    """Imports are local so a deployment only needs the SDK of the provider it uses."""
    if provider == "gemini":
        from agents.gemini import GeminiLLM  # noqa: PLC0415

        return GeminiLLM(api_key=api_key)
    from anthropic import AsyncAnthropic  # noqa: PLC0415

    from agents.llm import AnthropicLLM  # noqa: PLC0415

    return AnthropicLLM(AsyncAnthropic(api_key=api_key) if api_key else None)
