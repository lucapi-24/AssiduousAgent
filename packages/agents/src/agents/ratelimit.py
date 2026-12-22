"""Requests-per-minute limiter shared by every call a process makes to one model.

Free tiers cap requests per minute per model. Without a shared limit, a worker processing
several documents at once fires a burst of calls, gets 429 and waits a minute; with it, calls
queue and leave at the allowed pace.
"""

import asyncio
import logging
import time
from collections import deque
from collections.abc import Callable
from typing import Protocol

logger = logging.getLogger(__name__)

WINDOW_S = 60.0


class Limiter(Protocol):
    """Waits until one more request may leave. The app passes one shared by every worker."""

    async def acquire(self) -> None: ...


class RateLimiter:
    """At most ``per_minute`` acquisitions in any sliding 60-second window."""

    def __init__(
        self,
        per_minute: int,
        *,
        name: str = "",
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if per_minute < 1:
            msg = "per_minute must be at least 1"
            raise ValueError(msg)
        self.per_minute = per_minute
        self._name = name
        self._clock = clock
        self._sent: deque[float] = deque()
        self._lock = asyncio.Lock()

    def _wait_s(self) -> float:
        now = self._clock()
        while self._sent and now - self._sent[0] >= WINDOW_S:
            self._sent.popleft()
        if len(self._sent) < self.per_minute:
            return 0.0
        return WINDOW_S - (now - self._sent[0])

    async def acquire(self) -> None:
        # The lock keeps callers in order: the first to wait is the first to go.
        async with self._lock:
            wait = self._wait_s()
            if wait > 0:
                logger.info(
                    "%s: waiting %.0fs for the limit of %d requests per minute",
                    self._name or "LLM",
                    wait,
                    self.per_minute,
                )
                await asyncio.sleep(wait)
                self._wait_s()  # drop the entry that just expired
            self._sent.append(self._clock())
