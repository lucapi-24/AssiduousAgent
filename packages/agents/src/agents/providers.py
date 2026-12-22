"""Choose the LLM provider by configuration. Agents only see ``StructuredLLM``."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from agents.llm import Effort, StructuredLLM
from agents.ratelimit import Limiter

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
# Parallel extraction calls per document. Gemini's free tier allows a few requests per minute;
# 429s are retried, so a small pool is faster overall than strict serialisation.
DEFAULT_CONCURRENCY: dict[Provider, int] = {"gemini": 3, "anthropic": 4}
# Reasoning spent on extraction. Gemini Flash reads printed tables well without much thinking,
# and its thinking tokens are generated before the answer, so "medium" mostly adds latency.
# Every figure is verified against the page in code either way.
DEFAULT_EXTRACT_EFFORT: dict[Provider, Effort] = {"gemini": "low", "anthropic": "medium"}


# Requests per minute per Gemini model, shared by every document being read. Below the
# free tier's per-minute quota so calls queue instead of hitting 429 and waiting a minute.
GEMINI_DEFAULT_RPM = 8
# Answers when the default Gemini model is out of capacity (503), a common free-tier failure.
GEMINI_FALLBACK_MODEL = "gemini-3.1-flash-lite"


def build_llm(
    provider: Provider,
    api_key: str | None,
    *,
    fallback_model: str | None = None,
    requests_per_minute: int | None = None,
    limiter: Callable[[str], Limiter] | None = None,
) -> StructuredLLM:
    """Imports are local so a deployment only needs the SDK of the provider it uses."""
    if provider == "gemini":
        from agents.gemini import GeminiLLM  # noqa: PLC0415

        return GeminiLLM(
            api_key=api_key,
            fallback_model=fallback_model or GEMINI_FALLBACK_MODEL,
            requests_per_minute=requests_per_minute,
            limiter=limiter,
        )
    try:
        from anthropic import AsyncAnthropic  # noqa: PLC0415

        from agents.anthropic_llm import AnthropicLLM  # noqa: PLC0415
    except ImportError as exc:
        msg = "LLM_PROVIDER=anthropic needs the optional extra: install agents[anthropic]"
        raise RuntimeError(msg) from exc

    return AnthropicLLM(AsyncAnthropic(api_key=api_key) if api_key else None)
