"""``StructuredLLM`` backed by the Gemini API (works with the free tier of Google AI Studio)."""

import asyncio
import logging
import random
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any

import httpx
from google import genai
from google.genai import errors, types
from pydantic import BaseModel, ValidationError

from agents.llm import ContentPart, Effort, LLMError, LLMResult, LLMUsage, TextPart
from agents.ratelimit import Limiter, RateLimiter

_THINKING = {
    "low": types.ThinkingLevel.LOW,
    "medium": types.ThinkingLevel.MEDIUM,
    "high": types.ThinkingLevel.HIGH,
    "xhigh": types.ThinkingLevel.HIGH,
    "max": types.ThinkingLevel.HIGH,
}
logger = logging.getLogger(__name__)

# One request may not hang the document: past this the call is cancelled and retried.
DEFAULT_TIMEOUT_S = 180.0
_STALL_GRACE_S = 10.0  # extra wait on top of the HTTP timeout before cancelling the call
# Free-tier quotas answer 429 and busy models 503; back off and retry instead of failing the
# document. Retries are ours (not the SDK's) so every one is logged with its reason.
_QUOTA_STATUS = 429  # our own per-minute/day quota, not Google's capacity
_RETRY_STATUS = {408, 429, 500, 502, 503, 504}
DEFAULT_ATTEMPTS = 6
# Google resets daily quotas at midnight Pacific time; standard time is close enough (at worst
# a spent model is tried once more an hour early and marked spent again).
_QUOTA_TZ = timezone(timedelta(hours=-8))
_INITIAL_DELAY_S = 4.0
_MAX_DELAY_S = 60.0
_BAD_FINISH = {
    types.FinishReason.MAX_TOKENS: "ran out of output tokens",
    types.FinishReason.SAFETY: "blocked the response for safety",
    types.FinishReason.RECITATION: "blocked the response for recitation",
}


def _to_part(part: ContentPart) -> types.Part:
    if isinstance(part, TextPart):
        return types.Part.from_text(text=part.text)
    return types.Part.from_bytes(data=part.png, mime_type="image/png")


def _retry_delay(exc: errors.APIError, attempt: int) -> float:
    """Honour the server's RetryInfo when a 429 carries one, else exponential backoff."""
    body = exc.details if isinstance(exc.details, dict) else {}
    error = body.get("error", body)
    details = error.get("details", []) if isinstance(error, dict) else []
    for detail in details if isinstance(details, list) else []:
        delay = detail.get("retryDelay") if isinstance(detail, dict) else None
        if isinstance(delay, str) and delay.endswith("s"):
            try:
                return min(float(delay[:-1]) + 1, _MAX_DELAY_S)
            except ValueError:
                break
    return min(_INITIAL_DELAY_S * 2.0**attempt, _MAX_DELAY_S) * random.uniform(0.8, 1.2)  # noqa: S311


def _quota_day() -> date:
    return datetime.now(UTC).astimezone(_QUOTA_TZ).date()


def _daily_quota(exc: errors.APIError) -> str | None:
    """The quota id when a 429 means the model's requests *per day* are used up.

    Waiting a minute cannot help then: the model is skipped until the quota resets.
    """
    if exc.code != _QUOTA_STATUS:
        return None
    body = exc.details if isinstance(exc.details, dict) else {}
    error = body.get("error", body)
    details = error.get("details", []) if isinstance(error, dict) else []
    for detail in details if isinstance(details, list) else []:
        violations = detail.get("violations", []) if isinstance(detail, dict) else []
        for violation in violations if isinstance(violations, list) else []:
            quota = violation.get("quotaId", "") if isinstance(violation, dict) else ""
            if isinstance(quota, str) and "PerDay" in quota:
                return quota
    return None


class GeminiLLM:
    def __init__(
        self,
        client: genai.Client | None = None,
        *,
        api_key: str | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        attempts: int = DEFAULT_ATTEMPTS,
        fallback_model: str | None = None,
        requests_per_minute: int | None = None,
        limiter: Callable[[str], Limiter] | None = None,
    ) -> None:
        """``fallback_model`` answers when the requested model is busy (503) or stalls.

        Google's free tier often runs out of capacity for its newest model while smaller ones
        still answer; retries alternate between both. Usage reports the model that answered.
        ``limiter`` makes the limiter of a model, to share one between processes.
        """
        self._client = client or genai.Client(
            api_key=api_key, http_options=types.HttpOptions(timeout=int(timeout_s * 1000))
        )
        self._timeout_s = timeout_s
        self._attempts = attempts
        self._fallback = fallback_model
        # Quotas are per model, so each model gets its own limiter, shared by every caller.
        self._rpm = requests_per_minute
        self._new_limiter = limiter
        self._limiters: dict[str, Limiter] = {}
        # Models whose daily quota is used up: quota day it happened and the quota id.
        self._spent: dict[str, tuple[date, str]] = {}

    def _limiter(self, model: str) -> Limiter | None:
        if self._rpm is None:
            return None
        if model not in self._limiters:
            self._limiters[model] = (
                self._new_limiter(model)
                if self._new_limiter
                else RateLimiter(self._rpm, name=model)
            )
        return self._limiters[model]

    @staticmethod
    def _model_for(model: str, fallback: str | None, attempt: int, busy: bool) -> str:
        if busy and fallback and fallback != model and attempt % 2 == 1:
            return fallback
        return model

    def _is_spent(self, model: str) -> bool:
        spent = self._spent.get(model)
        if spent is not None and spent[0] != _quota_day():
            del self._spent[model]  # a new quota day: try the model again
            spent = None
        return spent is not None

    def _available(self, requested: str, fallback: str | None, attempt: int, busy: bool) -> str:
        """The model for this attempt, skipping one whose daily quota is used up."""
        model = self._model_for(requested, fallback, attempt, busy)
        if not self._is_spent(model):
            return model
        other = fallback if model == requested else requested
        if other and other != model and not self._is_spent(other):
            return other
        candidates = {requested, fallback} - {None}
        spent = ", ".join(f"{m} ({q})" for m, (_, q) in self._spent.items() if m in candidates)
        msg = (
            f"Daily Gemini request quota used up for {spent}; it resets at midnight "
            "Pacific time. Retry the document then."
        )
        raise LLMError(msg)

    async def _generate(
        self, requested: str, contents: Any, config: Any, allow_fallback: bool = True
    ) -> tuple[Any, str]:
        fallback = self._fallback if allow_fallback else None
        busy = False  # capacity problem (503/timeout) seen: alternate with the fallback model
        model = requested
        for attempt in range(self._attempts):
            model = self._available(requested, fallback, attempt, busy)
            if (limiter := self._limiter(model)) is not None:
                await limiter.acquire()
            started = time.monotonic()
            delay = min(_INITIAL_DELAY_S * 2.0**attempt, _MAX_DELAY_S)
            try:
                # Belt and braces: the HTTP timeout does not cover every stall of the stream.
                response = await asyncio.wait_for(
                    self._client.aio.models.generate_content(
                        model=model, contents=contents, config=config
                    ),
                    timeout=self._timeout_s + _STALL_GRACE_S,
                )
            except errors.APIError as exc:
                if exc.code not in _RETRY_STATUS:
                    raise
                if (quota := _daily_quota(exc)) is not None:
                    self._spent[model] = (_quota_day(), quota)
                    if attempt == self._attempts - 1:
                        msg = f"{model} failed after {self._attempts} attempts ({quota})"
                        raise LLMError(msg) from exc
                    next_model = self._available(
                        requested, fallback, attempt, busy
                    )  # raises if none
                    logger.warning(
                        "%s: daily quota used up (%s), using %s until it resets",
                        model,
                        quota,
                        next_model,
                    )
                    continue
                reason = f"HTTP {exc.code} {exc.status or ''}".strip()
                delay = _retry_delay(exc, attempt)
                busy = busy or exc.code != _QUOTA_STATUS
            except (TimeoutError, httpx.TimeoutException, httpx.TransportError) as exc:
                reason = f"{type(exc).__name__} after {time.monotonic() - started:.0f}s"
                busy = True
            else:
                return response, model
            if busy and self._model_for(requested, fallback, attempt + 1, busy) != model:
                delay = 1.0  # a different model has its own capacity: no need to wait
            if attempt == self._attempts - 1:
                msg = f"{model} failed after {self._attempts} attempts ({reason})"
                raise LLMError(msg)
            logger.warning(
                "%s: %s, retry %d/%d with %s in %.0fs",
                model,
                reason,
                attempt + 1,
                self._attempts - 1,
                self._model_for(requested, fallback, attempt + 1, busy),
                delay,
            )
            await asyncio.sleep(delay)
        raise AssertionError("unreachable")  # pragma: no cover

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
        config = types.GenerateContentConfig(
            system_instruction=system,
            response_mime_type="application/json",
            response_json_schema=output_type.model_json_schema(),
            max_output_tokens=max_tokens,
            thinking_config=types.ThinkingConfig(thinking_level=_THINKING[effort]),
        )
        contents: Any = [types.Content(role="user", parts=[_to_part(p) for p in content])]
        started = time.monotonic()
        response, model = await self._generate(model, contents, config, allow_fallback)
        elapsed = time.monotonic() - started
        candidate = response.candidates[0] if response.candidates else None
        if candidate is None:
            msg = f"{model} returned no candidates ({response.prompt_feedback})"
            raise LLMError(msg)
        if candidate.finish_reason in _BAD_FINISH:
            msg = f"{model} {_BAD_FINISH[candidate.finish_reason]}"
            meta = response.usage_metadata
            if meta and candidate.finish_reason == types.FinishReason.MAX_TOKENS:
                # Thinking tokens count against max_output_tokens on Gemini.
                msg += f" ({meta.thoughts_token_count or 0} of {max_tokens} spent thinking)"
            raise LLMError(msg)
        try:
            output = output_type.model_validate_json(response.text or "")
        except ValidationError as exc:
            msg = f"{model} returned JSON that does not match {output_type.__name__}"
            raise LLMError(msg) from exc
        usage = response.usage_metadata
        result = LLMResult(
            output=output,
            usage=LLMUsage(
                model=model,
                input_tokens=(usage.prompt_token_count or 0) if usage else 0,
                output_tokens=(usage.candidates_token_count or 0) if usage else 0,
                cache_read_input_tokens=(usage.cached_content_token_count or 0) if usage else 0,
                thinking_tokens=(usage.thoughts_token_count or 0) if usage else 0,
            ),
        )
        logger.info(
            "%s answered in %.1fs (in %d, out %d, thinking %d tokens)",
            model,
            elapsed,
            result.usage.input_tokens,
            result.usage.output_tokens,
            result.usage.thinking_tokens,
        )
        return result
