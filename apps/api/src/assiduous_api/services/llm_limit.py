"""Requests-per-minute limit of a model, shared by every worker through Redis."""

import asyncio
from collections.abc import Awaitable
from typing import cast
from uuid import uuid4

import structlog
from redis.asyncio import Redis
from redis.exceptions import RedisError

from agents.ratelimit import WINDOW_S, RateLimiter

log = structlog.get_logger()

# Bookings are a little over a minute apart, because a busy machine may send one request a few
# milliseconds late and the next one on time.
_SPACING_S = WINDOW_S + 1

# Books the next free moment and returns how long to wait for it. Each booking comes at least
# one window after the one `limit` places before it, so no 60 seconds ever hold more than
# `limit`; and callers leave in the order they asked, whichever worker they are on. The clock
# is the Redis server's, so workers on different machines need not agree on the time.
_BOOK = """
local t = redis.call('TIME')
local now = t[1] * 1000 + math.floor(t[2] / 1000)
local limit, window = tonumber(ARGV[1]), tonumber(ARGV[2])
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - window)
local at = now
if redis.call('ZCARD', KEYS[1]) >= limit then
  local earlier = redis.call('ZRANGE', KEYS[1], -limit, -limit, 'WITHSCORES')
  at = math.max(now, tonumber(earlier[2]) + window)
end
redis.call('ZADD', KEYS[1], at, ARGV[3])
redis.call('PEXPIRE', KEYS[1], at - now + window + 1000)
return at - now
"""


class SharedRateLimiter:
    def __init__(
        self, redis: Redis, model: str, per_minute: int, *, window_s: float = _SPACING_S
    ) -> None:
        self._redis = redis
        self._key = f"llm:rpm:{model}"
        self._model = model
        self._per_minute = per_minute
        self._window_ms = int(window_s * 1000)
        # If Redis is away the worker keeps to the limit on its own.
        self._local = RateLimiter(per_minute, name=model)

    async def acquire(self) -> None:
        try:
            booking = self._redis.eval(
                _BOOK, 1, self._key, str(self._per_minute), str(self._window_ms), uuid4().hex
            )
            # redis-py types one signature for its sync and async clients.
            wait_ms = await cast(Awaitable[int], booking)
        except (RedisError, OSError) as exc:
            log.warning("llm_limit.redis_unavailable", error=str(exc))
            await self._local.acquire()
            return
        if wait_ms > 0:
            log.info("llm_limit.waiting", model=self._model, seconds=round(wait_ms / 1000, 1))
            await asyncio.sleep(wait_ms / 1000)
