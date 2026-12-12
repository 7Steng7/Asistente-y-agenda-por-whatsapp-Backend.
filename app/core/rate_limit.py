"""Fixed-window request limits in Redis (ADR 0006)."""

import time

from app.core.errors import TooManyRequests
from app.core.redis import get_redis


async def hit(key: str, *, limit: int, window_seconds: int) -> None:
    """Counts one request for `key`; raises TooManyRequests once over `limit` in the window."""
    now = time.time()
    window = int(now // window_seconds)
    bucket = f"rate:{key}:{window}"
    redis = get_redis()
    count = await redis.incr(bucket)
    if count == 1:
        await redis.expire(bucket, window_seconds + 1)
    if count > limit:
        retry_after = max(1, int((window + 1) * window_seconds - now))
        raise TooManyRequests(retry_after)
