"""Webhook HMAC-SHA256 raw-body signature, timestamp tolerance, and replay protection."""
import hashlib
import hmac
import time

# Bounded in-memory fallback when Redis is not configured
_REPLAY_CACHE: dict[str, float] = {}
_MAX_LOCAL_CACHE = 2048


def _check_and_mark_replay(replay_key: str, ttl_seconds: int, redis_client=None) -> bool:
    """Return True if replay_key was already seen (replay attack), else record it and return False."""
    if redis_client is not None:
        was_set = redis_client.set(f"webhook_replay:{replay_key}", "1", nx=True, ex=ttl_seconds)
        return not bool(was_set)

    now = time.time()
    if len(_REPLAY_CACHE) >= _MAX_LOCAL_CACHE:
        expired = [k for k, exp in _REPLAY_CACHE.items() if exp <= now]
        for k in expired:
            _REPLAY_CACHE.pop(k, None)
        if len(_REPLAY_CACHE) >= _MAX_LOCAL_CACHE:
            _REPLAY_CACHE.clear()

    if replay_key in _REPLAY_CACHE and _REPLAY_CACHE[replay_key] > now:
        return True
    _REPLAY_CACHE[replay_key] = now + ttl_seconds
    return False


def compute_webhook_signature(raw_body: bytes, timestamp: str, secret: str) -> str:
    """Compute hex HMAC-SHA256 over '<timestamp>.<raw_body>'."""
    signed_payload = timestamp.encode('utf-8') + b'.' + raw_body
    return hmac.new(secret.encode('utf-8'), signed_payload, hashlib.sha256).hexdigest()


def verify_webhook_signature(
    raw_body: bytes,
    signature_header: str | None,
    timestamp_header: str | None,
    secret: str | None,
    *,
    tolerance_seconds: int = 300,
    now_ts: float | None = None,
    redis_client=None,
) -> tuple[bool, str | None]:
    """Verify raw-body HMAC-SHA256 signature, timestamp freshness, and replay protection."""
    if not secret:
        return False, 'Webhook secret is not configured.'
    if not signature_header or not timestamp_header:
        return False, 'Missing signature or timestamp header.'

    try:
        ts = int(str(timestamp_header).strip())
    except ValueError:
        return False, 'Invalid timestamp header.'

    current = time.time() if now_ts is None else float(now_ts)
    if abs(current - ts) > tolerance_seconds:
        return False, 'Webhook timestamp outside tolerance window.'

    sig = str(signature_header).strip()
    sig = sig.removeprefix('sha256=')

    expected = compute_webhook_signature(raw_body, str(ts), secret)
    if not hmac.compare_digest(expected, sig):
        return False, 'Invalid webhook signature.'

    replay_key = hashlib.sha256(f'{ts}.{sig}'.encode()).hexdigest()
    if _check_and_mark_replay(replay_key, tolerance_seconds, redis_client=redis_client):
        return False, 'Replay detected: webhook already processed.'

    return True, None
