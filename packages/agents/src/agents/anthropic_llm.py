"""``StructuredLLM`` on the Claude Messages API. Needs the optional ``anthropic`` extra."""

import base64
from typing import Any

from anthropic import AsyncAnthropic
from pydantic import BaseModel

from agents.llm import (
    ContentPart,
    Effort,
    LLMError,
    LLMResult,
    LLMUsage,
    TextPart,
)

# Models that support server-side refusal fallbacks (routes a declined request to another model).
_FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-2"}
_FALLBACK_BETA = "server-side-fallback-2026-07-01"


def _to_block(part: ContentPart) -> dict[str, Any]:
    if isinstance(part, TextPart):
        return {"type": "text", "text": part.text}
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/png",
            "data": base64.standard_b64encode(part.png).decode("ascii"),
        },
    }


class AnthropicLLM:
    """``StructuredLLM`` backed by the Claude Messages API with structured outputs."""

    def __init__(self, client: AsyncAnthropic | None = None) -> None:
        self._client = client or AsyncAnthropic()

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
        extra: dict[str, Any] = {}
        if allow_fallback and model in _FALLBACK_MODELS:
            extra = {"betas": [_FALLBACK_BETA], "fallbacks": "default"}
        # Plain dicts match the SDK's TypedDicts at runtime; mypy cannot narrow the union.
        messages: Any = [{"role": "user", "content": [_to_block(p) for p in content]}]
        response = await self._client.beta.messages.parse(
            model=model,
            max_tokens=max_tokens,
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=messages,
            output_format=output_type,
            output_config={"effort": effort},
            **extra,
        )
        if response.stop_reason == "refusal":
            msg = f"{model} declined the request"
            raise LLMError(msg)
        if response.stop_reason == "max_tokens":
            msg = f"{model} ran out of output tokens ({max_tokens})"
            raise LLMError(msg)
        parsed = response.parsed_output
        if parsed is None:
            msg = f"{model} returned no structured output"
            raise LLMError(msg)
        usage = response.usage
        return LLMResult(
            output=parsed,
            usage=LLMUsage(
                model=model,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cache_read_input_tokens=usage.cache_read_input_tokens or 0,
            ),
        )
