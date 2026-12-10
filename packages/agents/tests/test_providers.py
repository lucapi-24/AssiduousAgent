from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from google.genai import types
from pydantic import BaseModel

from agents.gemini import GeminiLLM
from agents.ingestion import IngestionConfig
from agents.llm import AnthropicLLM, ImagePart, LLMError, TextPart
from agents.providers import build_llm


class Answer(BaseModel):
    company: str
    pages: int


def _client(response: types.GenerateContentResponse) -> tuple[MagicMock, AsyncMock]:
    generate = AsyncMock(return_value=response)
    client = MagicMock()
    client.aio.models.generate_content = generate
    return client, generate


def _response(text: str, finish: types.FinishReason = types.FinishReason.STOP) -> Any:
    return types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(role="model", parts=[types.Part.from_text(text=text)]),
                finish_reason=finish,
            )
        ],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=120, candidates_token_count=30
        ),
    )


async def test_gemini_returns_validated_output_and_usage() -> None:
    client, generate = _client(_response('{"company": "Senus PLC", "pages": 31}'))
    llm = GeminiLLM(client)

    result = await llm.parse(
        model="gemini-3.8-flash",
        system="Classify.",
        content=[TextPart("page text"), ImagePart(b"\x89PNG fake")],
        output_type=Answer,
        max_tokens=500,
        effort="low",
    )

    assert result.output == Answer(company="Senus PLC", pages=31)
    assert (result.usage.input_tokens, result.usage.output_tokens) == (120, 30)
    kwargs = generate.call_args.kwargs
    config: types.GenerateContentConfig = kwargs["config"]
    assert config.response_mime_type == "application/json"
    assert config.response_json_schema == Answer.model_json_schema()
    assert config.system_instruction == "Classify."
    parts = kwargs["contents"][0].parts
    assert parts[0].text == "page text"
    assert parts[1].inline_data.mime_type == "image/png"


async def test_gemini_rejects_truncated_or_invalid_output() -> None:
    truncated, _ = _client(_response('{"company": "Sen', types.FinishReason.MAX_TOKENS))
    with pytest.raises(LLMError, match="output tokens"):
        await GeminiLLM(truncated).parse(
            model="m", system="s", content=[], output_type=Answer, max_tokens=5, effort="low"
        )
    wrong, _ = _client(_response('{"company": "Senus PLC"}'))
    with pytest.raises(LLMError, match="does not match Answer"):
        await GeminiLLM(wrong).parse(
            model="m", system="s", content=[], output_type=Answer, max_tokens=5, effort="low"
        )


def test_build_llm_by_provider() -> None:
    assert isinstance(build_llm("gemini", "key"), GeminiLLM)
    assert isinstance(build_llm("anthropic", "key"), AnthropicLLM)


def test_ingestion_config_per_provider() -> None:
    gemini = IngestionConfig.for_provider("gemini")
    assert gemini.strong_model.startswith("gemini-")
    assert gemini.max_concurrency == 2
    claude = IngestionConfig.for_provider("anthropic", strong_model="claude-sonnet-5-5")
    assert claude.fast_model == "claude-haiku-5-5"
    assert claude.strong_model == "claude-sonnet-5-5"
