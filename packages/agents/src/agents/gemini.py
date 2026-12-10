"""``StructuredLLM`` backed by the Gemini API (works with the free tier of Google AI Studio)."""

from typing import Any

from google import genai
from google.genai import types
from pydantic import BaseModel, ValidationError

from agents.llm import ContentPart, Effort, LLMError, LLMResult, LLMUsage, TextPart

_THINKING = {
    "low": types.ThinkingLevel.LOW,
    "medium": types.ThinkingLevel.MEDIUM,
    "high": types.ThinkingLevel.HIGH,
    "xhigh": types.ThinkingLevel.HIGH,
    "max": types.ThinkingLevel.HIGH,
}
# Free-tier quotas answer 429 often; back off and retry instead of failing the document.
_RETRY = types.HttpRetryOptions(
    attempts=6, initial_delay=5.0, max_delay=90.0, http_status_codes=[429, 500, 503]
)
_BAD_FINISH = {
    types.FinishReason.MAX_TOKENS: "ran out of output tokens",
    types.FinishReason.SAFETY: "blocked the response for safety",
    types.FinishReason.RECITATION: "blocked the response for recitation",
}


def _to_part(part: ContentPart) -> types.Part:
    if isinstance(part, TextPart):
        return types.Part.from_text(text=part.text)
    return types.Part.from_bytes(data=part.png, mime_type="image/png")


class GeminiLLM:
    def __init__(self, client: genai.Client | None = None, *, api_key: str | None = None) -> None:
        self._client = client or genai.Client(
            api_key=api_key, http_options=types.HttpOptions(retry_options=_RETRY)
        )

    async def parse[T: BaseModel](
        self,
        *,
        model: str,
        system: str,
        content: list[ContentPart],
        output_type: type[T],
        max_tokens: int,
        effort: Effort,
    ) -> LLMResult[T]:
        config = types.GenerateContentConfig(
            system_instruction=system,
            response_mime_type="application/json",
            response_json_schema=output_type.model_json_schema(),
            max_output_tokens=max_tokens,
            thinking_config=types.ThinkingConfig(thinking_level=_THINKING[effort]),
        )
        contents: Any = [types.Content(role="user", parts=[_to_part(p) for p in content])]
        response = await self._client.aio.models.generate_content(
            model=model, contents=contents, config=config
        )
        candidate = response.candidates[0] if response.candidates else None
        if candidate is None:
            msg = f"{model} returned no candidates ({response.prompt_feedback})"
            raise LLMError(msg)
        if candidate.finish_reason in _BAD_FINISH:
            msg = f"{model} {_BAD_FINISH[candidate.finish_reason]}"
            raise LLMError(msg)
        try:
            output = output_type.model_validate_json(response.text or "")
        except ValidationError as exc:
            msg = f"{model} returned JSON that does not match {output_type.__name__}"
            raise LLMError(msg) from exc
        usage = response.usage_metadata
        return LLMResult(
            output=output,
            usage=LLMUsage(
                model=model,
                input_tokens=(usage.prompt_token_count or 0) if usage else 0,
                output_tokens=(usage.candidates_token_count or 0) if usage else 0,
                cache_read_input_tokens=(usage.cached_content_token_count or 0) if usage else 0,
            ),
        )
