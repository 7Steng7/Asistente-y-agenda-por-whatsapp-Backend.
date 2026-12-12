"""Background jobs (ADR 0018). Call as `await queue.enqueue(...)` so tests can replace it."""

from typing import Any

from saq import Queue

from app.core.config import get_settings

QUEUE_NAME = "atiende"
_queue: Queue | None = None


def get_queue() -> Queue:
    global _queue  # one queue per process
    if _queue is None:
        _queue = Queue.from_url(get_settings().redis_url, name=QUEUE_NAME)
    return _queue


async def enqueue(function: str, *, key: str | None = None, **kwargs: Any) -> None:
    """`key` deduplicates: a second job with the same key waits for the first one."""
    options: dict[str, Any] = {"timeout": 120, "retries": 3, "retry_delay": 2.0}
    if key:
        options["key"] = key
    await get_queue().enqueue(function, **options, **kwargs)
