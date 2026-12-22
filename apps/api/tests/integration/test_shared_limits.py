"""Limits counted in Redis, seen by every process (needs a real Redis, REDIS_URL)."""

import asyncio
import time
from collections.abc import AsyncIterator
from uuid import uuid4

import httpx
import pytest
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from assiduous_api.core.config import Settings, get_settings
from assiduous_api.db.session import get_session
from assiduous_api.main import create_app
from assiduous_api.services.limits import RedisRequestLimiter, TooManyRequestsError
from assiduous_api.services.llm_limit import SharedRateLimiter

from .conftest import FakeQueue, auth, make_user

pytestmark = pytest.mark.integration


@pytest.fixture
async def redis(settings: Settings) -> AsyncIterator[Redis]:
    client = Redis.from_url(str(settings.redis_url))
    yield client
    await client.aclose()


async def test_workers_share_the_models_requests_per_minute(redis: Redis) -> None:
    model = f"test-{uuid4().hex}"
    # Three workers, each with its own object, and a "minute" of 0.4 s.
    workers = [SharedRateLimiter(redis, model, 3, window_s=0.4) for _ in range(3)]
    sent: list[float] = []

    async def call(worker: SharedRateLimiter) -> None:
        await worker.acquire()
        sent.append(time.monotonic())

    await asyncio.gather(*(call(workers[i % 3]) for i in range(9)))
    sent.sort()
    # The 4th call waits for the window of the 1st, the 5th for the 2nd... (timers may wake a
    # few milliseconds apart).
    assert all(b - a > 0.37 for a, b in zip(sent, sent[3:], strict=False))
    assert sent[-1] - sent[0] < 1.5  # and nobody waits longer than needed


async def test_llm_limit_holds_without_redis() -> None:
    gone = Redis.from_url("redis://localhost:1/0")
    await SharedRateLimiter(gone, "m", 5).acquire()  # falls back to this worker's own count


async def test_request_limit_is_shared_and_resets(redis: Redis) -> None:
    key = uuid4().hex
    one, two = RedisRequestLimiter(redis), RedisRequestLimiter(redis)
    await one.hit(key, limit=2, window_s=30)
    await two.hit(key, limit=2, window_s=30)
    with pytest.raises(TooManyRequestsError) as refused:
        await one.hit(key, limit=2, window_s=30)
    assert 0 < refused.value.retry_after_seconds <= 30
    await two.reset(key)
    await one.hit(key, limit=2, window_s=30)


async def test_api_limits_each_person_and_login_guesses(
    redis: Redis, settings: Settings, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    settings.rate_limit_per_user_per_minute = 3
    settings.login_attempts_per_account_per_15_minutes = 2
    app = create_app(settings, queue=FakeQueue(), limiter=RedisRequestLimiter(redis))

    async def session_override() -> AsyncIterator[AsyncSession]:
        async with sessionmaker() as session:
            yield session

    app.dependency_overrides[get_session] = session_override
    app.dependency_overrides[get_settings] = lambda: settings
    busy, other = await make_user(sessionmaker), await make_user(sessionmaker)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test/api/v1") as client:
        codes = [
            (await client.get("/companies", headers=auth(busy, settings))).status_code
            for _ in range(4)
        ]
        assert codes == [200, 200, 200, 429]
        assert (await client.get("/companies", headers=auth(other, settings))).status_code == 200

        guesses = [
            await client.post("/auth/login", json={"email": busy.email, "password": "wrong"})
            for _ in range(3)
        ]
        assert [g.status_code for g in guesses] == [401, 401, 429]
        assert int(guesses[-1].headers["retry-after"]) > 0
