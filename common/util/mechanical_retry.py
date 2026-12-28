# ==========================================================
# common/util/mechanical_retry.py
# ==========================================================

import asyncio
from typing import Optional, Callable, Awaitable, TypeVar

from config.log.logger import logger

T = TypeVar("T")


async def retry_operation(
    operation: Callable[[], Awaitable[T]],
    retries: int = 3,
    base_interval: float = 0.1,
) -> T:
    """
    Retries an asynchronous operation using exponential backoff.

    Args:
        operation: Async callable to execute.
        retries: Maximum retry attempts.
        base_interval: Initial delay (seconds).

    Returns:
        Result of the operation.

    Raises:
        Exception: Re-raises last exception if all retries fail.
    """

    last_exception: Optional[Exception] = None

    for attempt in range(retries):
        try:
            return await operation()
        except Exception as exc:
            last_exception = exc

            logger.warning(
                "Operation attempt %d/%d failed: %s",
                attempt + 1,
                retries,
                str(exc),
            )

            await asyncio.sleep(base_interval * (2 ** attempt))

    if last_exception:
        raise last_exception

    raise RuntimeError("Retry mechanism failed without exception.")