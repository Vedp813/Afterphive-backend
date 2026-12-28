import os
from typing import Optional

import redis.asyncio as aioredis
from dotenv import load_dotenv

from config.log.logger import logger

load_dotenv()

REDIS_URL = (os.getenv("REDIS_URL") or "").strip()

redis_client: Optional[aioredis.Redis] = None

if REDIS_URL:
    try:
        redis_client = aioredis.Redis.from_url(
            REDIS_URL,
            decode_responses=True,
            socket_timeout=3,
        )
    except Exception as exc:
        logger.warning(f"Failed to initialize Redis client ({exc}); falling back to in-memory rate limiting.")
        redis_client = None
else:
    logger.info("REDIS_URL not configured — using zero-cost in-memory rate limiter.")
