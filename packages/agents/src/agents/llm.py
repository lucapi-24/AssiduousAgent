"""Thin, typed boundary around the LLM provider.

Agents depend on the ``StructuredLLM`` protocol, not on the SDK, so every step can be tested with
a fake and the provider can be swapped. The implementations live in ``gemini`` and
``anthropic_llm``; each SDK is only needed by the deployment that uses it.
"""

from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel

Effort = Literal["low", "medium", "high", "xhigh", "max"]


@dataclass(frozen=True, slots=True)
class TextPart:
    text: str


@dataclass(frozen=True, slots=True)
class ImagePart:
    png: bytes


ContentPart = TextPart | ImagePart


@dataclass(frozen=True, slots=True)
class LLMUsage:
    model: str
    input_tokens: int
    output_tokens: int
    cache_read_input_tokens: int = 0
    thinking_tokens: int = 0  # reasoning tokens, billed and timed as output (Gemini reports them)


@dataclass(frozen=True, slots=True)
class LLMResult[T: BaseModel]:
    output: T
    usage: LLMUsage


class LLMError(RuntimeError):
    """The model did not return a usable structured answer."""


class StructuredLLM(Protocol):
    async def parse[T: BaseModel](
        self,
        *,
        model: str,
        system: str,
        content: list[ContentPart],
        output_type: type[T],
        max_tokens: int,
        effort: Effort,
        allow_fallback: bool = True,
    ) -> LLMResult[T]:
        """``allow_fallback=False``: only ``model`` may answer, never a weaker stand-in."""
        ...
