"""External API connect/read timeouts and Redis-backed circuit breakers."""
import logging
import time

from redis.exceptions import RedisError

from app.cache import _get_redis_client

logger = logging.getLogger(__name__)

# Explicit (connect_timeout_s, read_timeout_s) tuples within Vercel function limits
TIMEOUTS = {
    'gemini': (2.0, 6.5),
    'maps': (2.0, 4.0),
    'weather': (2.0, 4.0),
    'cloudinary': (2.0, 6.0),
    'sms': (2.0, 4.0),
    'oauth': (2.0, 5.0),
    'qstash': (2.0, 4.0),
}

BREAKER_SERVICES = frozenset({'gemini', 'maps', 'weather', 'cloudinary', 'sms'})


class CircuitBreaker:
    """Distributed circuit breaker backed by Redis with safe closed fallback."""

    def __init__(self, service: str, *, failure_threshold: int = 3, recovery_timeout: int = 60):
        self.service = service
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout

    def _keys(self) -> tuple[str, str, str]:
        prefix = f'bt:cb:{self.service}'
        return f'{prefix}:state', f'{prefix}:failures', f'{prefix}:opened_at'

    def get_state(self) -> str:
        client = _get_redis_client()
        if client is None:
            return 'closed'
        state_k, _, opened_k = self._keys()
        try:
            state = client.get(state_k) or 'closed'
            if state == 'open':
                opened_at = float(client.get(opened_k) or 0)
                if time.time() - opened_at >= self.recovery_timeout:
                    return 'half_open'
            return state
        except (RedisError, OSError, ValueError) as exc:
            logger.warning(f'CircuitBreaker get_state failed for {self.service}: {exc}')
            return 'closed'

    def allow_request(self) -> bool:
        """Return True if request may proceed (closed or half-open), False when open."""
        return self.get_state() != 'open'

    def record_success(self) -> None:
        client = _get_redis_client()
        if client is None:
            return
        state_k, fail_k, opened_k = self._keys()
        try:
            client.delete(state_k, fail_k, opened_k)
        except (RedisError, OSError) as exc:
            logger.warning(f'CircuitBreaker record_success failed for {self.service}: {exc}')

    def record_failure(self) -> str:
        client = _get_redis_client()
        if client is None:
            return 'closed'
        state_k, fail_k, opened_k = self._keys()
        try:
            failures = int(client.incr(fail_k))
            client.expire(fail_k, self.recovery_timeout * 2)
            if failures >= self.failure_threshold:
                client.setex(state_k, self.recovery_timeout * 2, 'open')
                client.setex(opened_k, self.recovery_timeout * 2, str(time.time()))
                return 'open'
            return 'closed'
        except (RedisError, OSError, ValueError) as exc:
            logger.warning(f'CircuitBreaker record_failure failed for {self.service}: {exc}')
            return 'closed'


def get_breaker(service: str) -> CircuitBreaker:
    return CircuitBreaker(service)
