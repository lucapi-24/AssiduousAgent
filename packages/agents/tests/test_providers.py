import asyncio
import sys
from datetime import date
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from google.genai import errors, types
from pydantic import BaseModel

from agents.anthropic_llm import AnthropicLLM
from agents.gemini import GeminiLLM
from agents.ingestion import IngestionConfig
from agents.llm import ImagePart, LLMError, TextPart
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


def test_build_llm_explains_a_missing_optional_sdk(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "anthropic", None)  # as if the extra were not installed
    with pytest.raises(RuntimeError, match=r"agents\[anthropic\]"):
        build_llm("anthropic", "key")


def test_ingestion_config_per_provider() -> None:
    gemini = IngestionConfig.for_provider("gemini")
    assert gemini.strong_model.startswith("gemini-")
    assert (gemini.max_concurrency, gemini.extract_effort) == (3, "low")
    tuned = IngestionConfig.for_provider("gemini", max_concurrency=1, extract_effort="high")
    assert (tuned.max_concurrency, tuned.extract_effort) == (1, "high")
    claude = IngestionConfig.for_provider("anthropic", strong_model="claude-sonnet-5-5")
    assert claude.fast_model == "claude-haiku-5-5"
    assert claude.strong_model == "claude-sonnet-5-5"


async def test_gemini_retries_busy_model_and_logs_it(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr("agents.gemini.asyncio.sleep", AsyncMock())
    busy = errors.ServerError(503, {"error": {"code": 503, "status": "UNAVAILABLE"}})
    client, generate = _client(_response('{"company": "Senus PLC", "pages": 31}'))
    generate.side_effect = [busy, _response('{"company": "Senus PLC", "pages": 31}')]

    with caplog.at_level("WARNING", logger="agents.gemini"):
        result = await GeminiLLM(client).parse(
            model="gemini-3.8-flash",
            system="Classify.",
            content=[TextPart("page")],
            output_type=Answer,
            max_tokens=500,
            effort="low",
        )

    assert result.output.pages == 31
    assert generate.await_count == 2
    assert "HTTP 503 UNAVAILABLE, retry 1/5 with gemini-3.8-flash" in caplog.text


async def test_gemini_honours_retry_delay_and_gives_up(monkeypatch: pytest.MonkeyPatch) -> None:
    sleep = AsyncMock()
    monkeypatch.setattr("agents.gemini.asyncio.sleep", sleep)
    quota = errors.ClientError(
        429,
        {
            "error": {
                "code": 429,
                "status": "RESOURCE_EXHAUSTED",
                "details": [
                    {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "7s"}
                ],
            }
        },
    )
    client, generate = _client(_response("{}"))
    generate.side_effect = quota

    with pytest.raises(LLMError, match="failed after 2 attempts"):
        await GeminiLLM(client, attempts=2).parse(
            model="gemini-3.8-flash",
            system="Classify.",
            content=[TextPart("page")],
            output_type=Answer,
            max_tokens=500,
            effort="low",
        )
    sleep.assert_awaited_once_with(8.0)


async def test_gemini_times_out_a_stalled_call(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("agents.gemini._STALL_GRACE_S", 0.0)

    async def stall(**_kwargs: Any) -> None:
        await asyncio.Event().wait()

    client, generate = _client(_response("{}"))
    generate.side_effect = stall

    with pytest.raises(LLMError, match="TimeoutError"):
        await GeminiLLM(client, timeout_s=0.05, attempts=1).parse(
            model="gemini-3.8-flash",
            system="Classify.",
            content=[TextPart("page")],
            output_type=Answer,
            max_tokens=500,
            effort="low",
        )


async def test_gemini_max_tokens_reports_thinking() -> None:
    response = _response("{", finish=types.FinishReason.MAX_TOKENS)
    response.usage_metadata.thoughts_token_count = 480
    client, _ = _client(response)

    with pytest.raises(LLMError, match="480 of 500 spent thinking"):
        await GeminiLLM(client).parse(
            model="gemini-3.8-flash",
            system="Classify.",
            content=[TextPart("page")],
            output_type=Answer,
            max_tokens=500,
            effort="low",
        )


async def test_gemini_falls_back_to_another_model_when_busy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleep = AsyncMock()
    monkeypatch.setattr("agents.gemini.asyncio.sleep", sleep)
    busy = errors.ServerError(503, {"error": {"code": 503, "status": "UNAVAILABLE"}})
    client, generate = _client(_response("{}"))
    generate.side_effect = [busy, _response('{"company": "Senus PLC", "pages": 31}')]

    result = await GeminiLLM(client, fallback_model="gemini-lite").parse(
        model="gemini-3.8-flash",
        system="Classify.",
        content=[TextPart("page")],
        output_type=Answer,
        max_tokens=500,
        effort="low",
    )

    assert [c.kwargs["model"] for c in generate.await_args_list] == [
        "gemini-3.8-flash",
        "gemini-lite",
    ]
    assert result.usage.model == "gemini-lite"  # usage names the model that answered
    sleep.assert_awaited_once_with(1.0)


async def test_gemini_quota_errors_do_not_switch_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("agents.gemini.asyncio.sleep", AsyncMock())
    quota = errors.ClientError(429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED"}})
    client, generate = _client(_response("{}"))
    generate.side_effect = [quota, _response('{"company": "Senus PLC", "pages": 31}')]

    await GeminiLLM(client, fallback_model="gemini-lite").parse(
        model="gemini-3.8-flash",
        system="Classify.",
        content=[TextPart("page")],
        output_type=Answer,
        max_tokens=500,
        effort="low",
    )

    assert [c.kwargs["model"] for c in generate.await_args_list] == ["gemini-3.8-flash"] * 2


def _daily_quota_error() -> errors.ClientError:
    return errors.ClientError(
        429,
        {
            "error": {
                "code": 429,
                "status": "RESOURCE_EXHAUSTED",
                "details": [
                    {
                        "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                        "violations": [
                            {"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}
                        ],
                    },
                    {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "20s"},
                ],
            }
        },
    )


async def _classify(llm: GeminiLLM) -> Any:
    return await llm.parse(
        model="gemini-3.8-flash",
        system="Classify.",
        content=[TextPart("page")],
        output_type=Answer,
        max_tokens=500,
        effort="low",
    )


async def test_gemini_fails_at_once_when_the_daily_quota_is_used_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleep = AsyncMock()
    monkeypatch.setattr("agents.gemini.asyncio.sleep", sleep)
    client, generate = _client(_response("{}"))
    generate.side_effect = _daily_quota_error()

    with pytest.raises(LLMError, match=r"Daily Gemini request quota used up for gemini-3\.8-flash"):
        await _classify(GeminiLLM(client))
    assert generate.await_count == 1
    sleep.assert_not_awaited()


async def test_gemini_uses_the_fallback_while_the_daily_quota_is_used_up(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    sleep = AsyncMock()
    monkeypatch.setattr("agents.gemini.asyncio.sleep", sleep)
    answer = '{"company": "Senus PLC", "pages": 31}'
    client, generate = _client(_response("{}"))
    generate.side_effect = [_daily_quota_error(), _response(answer), _response(answer)]
    llm = GeminiLLM(client, fallback_model="gemini-lite")

    with caplog.at_level("WARNING", logger="agents.gemini"):
        first = await _classify(llm)
        second = await _classify(llm)  # the spent model is not asked again

    assert [c.kwargs["model"] for c in generate.await_args_list] == [
        "gemini-3.8-flash",
        "gemini-lite",
        "gemini-lite",
    ]
    assert first.usage.model == second.usage.model == "gemini-lite"
    assert "daily quota used up" in caplog.text
    sleep.assert_not_awaited()

    # Next quota day the requested model is tried again.
    monkeypatch.setattr("agents.gemini._quota_day", lambda: date(2099, 1, 1))
    generate.side_effect = [_response(answer)]
    await _classify(llm)
    assert generate.await_args_list[-1].kwargs["model"] == "gemini-3.8-flash"


async def test_gemini_gives_up_when_both_daily_quotas_are_used_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("agents.gemini.asyncio.sleep", AsyncMock())
    client, generate = _client(_response("{}"))
    generate.side_effect = _daily_quota_error()

    with pytest.raises(LLMError, match=r"gemini-3\.8-flash .*gemini-lite"):
        await _classify(GeminiLLM(client, fallback_model="gemini-lite"))
    assert generate.await_count == 2


async def test_gemini_keeps_to_the_requested_model_when_fallback_is_not_allowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("agents.gemini.asyncio.sleep", AsyncMock())
    busy = errors.ServerError(503, {"error": {"code": 503, "status": "UNAVAILABLE"}})
    answer = '{"company": "Senus PLC", "pages": 31}'
    client, generate = _client(_response("{}"))
    generate.side_effect = [busy, busy, _response(answer), _daily_quota_error()]
    llm = GeminiLLM(client, fallback_model="gemini-lite")

    async def extract() -> Any:
        return await llm.parse(
            model="gemini-3.8-flash",
            system="Extract.",
            content=[TextPart("page")],
            output_type=Answer,
            max_tokens=500,
            effort="low",
            allow_fallback=False,
        )

    assert (await extract()).usage.model == "gemini-3.8-flash"
    with pytest.raises(LLMError, match="Daily Gemini request quota used up"):
        await extract()
    assert {c.kwargs["model"] for c in generate.await_args_list} == {"gemini-3.8-flash"}
