"""Protecting the API from too much at once: request counts per caller, and a gate for the
work that uses real memory or CPU."""

import asyncio
from collections.abc import AsyncIterator, Awaitable
from contextlib import asynccontextmanager
from typing import Protocol, cast

import structlog
from redis.asyncio import Redis
from redis.exceptions import RedisError

log = structlog.get_logger()


class TooManyRequestsError(Exception):
    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__(f"Too many requests. Try again in {retry_after_seconds} seconds")
        self.retry_after_seconds = retry_after_seconds


class BusyError(Exception):
    """The server has as much heavy work as it can take right now."""


class RequestLimiter(Protocol):
    async def hit(self, key: str, *, limit: int, window_s: int) -> None: ...

    async def reset(self, key: str) -> None: ...


_COUNT = """
local n = redis.call('INCR', KEYS[1])
if n == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
return {n, redis.call('TTL', KEYS[1])}
"""


class RedisRequestLimiter:
    """Counts requests per key in fixed windows, across every API process."""

    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def hit(self, key: str, *, limit: int, window_s: int) -> None:
        try:
            answer = self._redis.eval(_COUNT, 1, f"limit:{key}", str(window_s))
            # redis-py types one signature for its sync and async clients.
            count, ttl = await cast(Awaitable[tuple[int, int]], answer)
        except (RedisError, OSError) as exc:
            # Better to serve without counting than to turn everybody away.
            log.warning("limits.redis_unavailable", error=str(exc))
            return
        if count > limit:
            raise TooManyRequestsError(max(int(ttl), 1))

    async def reset(self, key: str) -> None:
        try:
            await self._redis.delete(f"limit:{key}")
        except (RedisError, OSError) as exc:
            log.warning("limits.redis_unavailable", error=str(exc))


class NoLimiter:
    """Counts nothing (tests that are not about limits)."""

    async def hit(self, key: str, *, limit: int, window_s: int) -> None:
        return

    async def reset(self, key: str) -> None:
        return


class Gate:
    """Lets ``slots`` callers in at once; the rest wait up to ``wait_s`` and are then told to
    come back, instead of piling up until the machine runs out of memory."""

    def __init__(self, slots: int, *, wait_s: float) -> None:
        self._slots = asyncio.Semaphore(slots)
        self._wait_s = wait_s

    @asynccontextmanager
    async def enter(self) -> AsyncIterator[None]:
        try:
            await asyncio.wait_for(self._slots.acquire(), self._wait_s)
        except TimeoutError as exc:
            msg = "The server is busy. Try again in a few seconds"
            raise BusyError(msg) from exc
        try:
            yield
        finally:
            self._slots.release()
