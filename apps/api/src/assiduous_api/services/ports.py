"""What the API needs from the outside, as protocols, so tests can pass their own."""

from typing import Any, Protocol


class JobQueue(Protocol):
    async def enqueue_job(self, function: str, *args: Any, **kwargs: Any) -> Any: ...
