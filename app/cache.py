"""Serverless-friendly Redis caching with explicit TTLs, prefix invalidation, and safe fallback."""
import json
import logging

from flask import current_app, has_app_context
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)

CACHE_TTLS = {
    'destinations': 300,   # 5 minutes
    'festivals': 300,      # 5 minutes
    'weather': 1800,       # 30 minutes
    'crowd': 300,          # 5 minutes
    'price_bands': 1800,   # 30 minutes
}


def _get_redis_client():
    if not has_app_context():
        return None
    redis_url = (current_app.config.get('REDIS_URL') or '').strip()
    if not redis_url:
        return None
    try:
        import redis
        return redis.from_url(
            redis_url,
            socket_connect_timeout=1.5,
            socket_timeout=1.5,
            decode_responses=True,
        )
    except (RedisError, OSError, ValueError) as exc:
        logger.warning(f'Redis client init failed, falling back: {exc}')
        return None


def cache_get_json(key: str):
    """Fetch JSON-decoded value from Redis; returns None on miss or Redis error."""
    client = _get_redis_client()
    if client is None:
        return None
    try:
        raw = client.get(f'bt:{key}')
        return json.loads(raw) if raw is not None else None
    except (RedisError, OSError, ValueError) as exc:
        logger.warning(f'Redis GET failed for {key}, falling back: {exc}')
        return None


def cache_set_json(key: str, value, ttl_seconds: int) -> bool:
    """Store JSON-encoded value in Redis with TTL; returns False on error."""
    client = _get_redis_client()
    if client is None:
        return False
    try:
        client.setex(f'bt:{key}', max(1, int(ttl_seconds)), json.dumps(value, default=str))
        return True
    except (RedisError, OSError, ValueError) as exc:
        logger.warning(f'Redis SETEX failed for {key}, falling back: {exc}')
        return False


def cache_invalidate_prefix(prefix: str) -> int:
    """Delete all keys matching 'bt:<prefix>*' safely using SCAN."""
    client = _get_redis_client()
    if client is None:
        return 0
    deleted = 0
    try:
        cursor = 0
        pattern = f'bt:{prefix}*'
        while True:
            cursor, keys = client.scan(cursor=cursor, match=pattern, count=100)
            if keys:
                deleted += int(client.delete(*keys))
            if cursor == 0:
                break
    except (RedisError, OSError, ValueError) as exc:
        logger.warning(f'Redis invalidation failed for {prefix}: {exc}')
    return deleted
