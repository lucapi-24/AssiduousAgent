import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from google.genai import types
from pydantic import BaseModel

from agents.gemini import GeminiLLM
from agents.llm import TextPart
from agents.ratelimit import RateLimiter


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(round(seconds, 3))
        self.now += seconds


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    fake = FakeClock()
    monkeypatch.setattr("agents.ratelimit.asyncio.sleep", fake.sleep)
    return fake


async def test_calls_beyond_the_limit_wait_for_the_window(clock: FakeClock) -> None:
    limiter = RateLimiter(3, clock=clock)
    for at in (0.0, 1.0, 2.0):
        clock.now = at
        await limiter.acquire()
    assert clock.sleeps == []

    clock.now = 10.0
    await limiter.acquire()  # 4th in a minute: waits until the 1st is 60 s old
    assert clock.sleeps == [50.0]
    assert clock.now == 60.0

    await limiter.acquire()  # the 2nd left at 1 s
    assert clock.sleeps == [50.0, 1.0]


async def test_concurrent_callers_share_one_limit(clock: FakeClock) -> None:
    limiter = RateLimiter(2, clock=clock)
    await asyncio.gather(*(limiter.acquire() for _ in range(5)))
    # Two go at once, then two a minute later, then the last one.
    assert clock.sleeps == [60.0, 60.0]
    assert clock.now == 120.0


def test_limit_must_allow_a_request() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        RateLimiter(0)


class Answer(BaseModel):
    company: str


def _response() -> types.GenerateContentResponse:
    return types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(
                    role="model", parts=[types.Part.from_text(text='{"company": "Senus"}')]
                ),
                finish_reason=types.FinishReason.STOP,
            )
        ]
    )


async def test_gemini_limits_each_model_separately(clock: FakeClock) -> None:
    client = MagicMock()
    client.aio.models.generate_content = AsyncMock(return_value=_response())
    llm = GeminiLLM(client, requests_per_minute=1)

    async def ask(model: str) -> None:
        await llm.parse(
            model=model,
            system="s",
            content=[TextPart("p")],
            output_type=Answer,
            max_tokens=10,
            effort="low",
        )

    await ask("flash")
    await ask("lite")  # its own quota: no wait
    assert clock.sleeps == []
    await ask("flash")  # second call to the same model in a minute
    assert len(clock.sleeps) == 1
