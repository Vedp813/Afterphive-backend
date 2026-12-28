import hashlib
import time
from typing import Dict, Tuple

from fastapi import HTTPException

from config.log.logger import logger
from config.redis.redis_client import redis_client

# In-memory fallback store: key -> (count, expires_at_epoch)
_memory_buckets: Dict[str, Tuple[int, float]] = {}


def _check_memory_rate_limit(key: str, time_window: int, max_requests: int) -> None:
    now = time.monotonic()
    entry = _memory_buckets.get(key)
    if entry is None or now >= entry[1]:
        _memory_buckets[key] = (1, now + time_window)
        return

    count, expires_at = entry
    count += 1
    _memory_buckets[key] = (count, expires_at)
    if count > max_requests:
        ttl = max(1, int(expires_at - now))
        raise HTTPException(
            status_code=429,
            detail=f"Rate limit exceeded. Try again in {ttl} seconds.",
        )


async def rate_limiter(
    *,
    uid: str = "",
    func_name: str,
    time_window: int,
    max_requests: int = 60,
) -> None:
    """
    Enforces a per-user, per-function rate limit using Redis when configured,
    with automatic in-memory fallback for zero-cost free hosting.
    """
    key_hash = hashlib.sha1(func_name.encode()).hexdigest()
    key = f"rate_limiter:{uid}:{key_hash}"

    if redis_client is None:
        _check_memory_rate_limit(key, time_window, max_requests)
        return

    try:
        current = await redis_client.incr(key)
        if current == 1:
            await redis_client.expire(key, time_window)
        elif await redis_client.ttl(key) == -1:
            await redis_client.expire(key, time_window)

        if current > max_requests:
            ttl = await redis_client.ttl(key)
            logger.warning(
                f"Rate limit exceeded for user: {uid}, function: {func_name}. TTL: {ttl}s"
            )
            raise HTTPException(
                status_code=429,
                detail=f"Rate limit exceeded. Try again in {max(1, ttl)} seconds.",
            )
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning(f"Redis unavailable in rate_limiter ({exc}); using memory fallback.")
        _check_memory_rate_limit(key, time_window, max_requests)
