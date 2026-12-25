"""Idempotency key enforcement backed by Redis + PostgreSQL/SQLite fallback."""
import hashlib
import json

from flask import request

from app.cache import cache_get_json, cache_set_json
from app.extensions import db
from app.models import IdempotencyKey

IDEMPOTENCY_TTL_SECONDS = 86400  # 24 hours


def extract_idempotency_key() -> str | None:
    """Read Idempotency-Key from HTTP header, form data, or JSON body."""
    key = (request.headers.get('Idempotency-Key') or '').strip()
    if not key:
        key = (request.form.get('idempotency_key') or '').strip()
    if not key:
        body = request.get_json(silent=True) or {}
        if isinstance(body, dict):
            key = str(body.get('idempotency_key') or '').strip()
    return key[:128] if key else None


def hash_request_payload(payload: dict) -> str:
    canonical = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


def check_idempotency(user_id: int, scope: str, key: str, payload: dict) -> tuple[str, dict | str | None]:
    """Check if (user_id, scope, key) already ran.

    Returns:
      ('new', request_hash)
      ('replay', {'status': int, 'body': dict|str})
      ('conflict', None) — same key reused with different payload
    """
    req_hash = hash_request_payload(payload)
    redis_key = f'idem:{user_id}:{scope}:{key}'
    cached = cache_get_json(redis_key)
    if isinstance(cached, dict):
        if cached.get('request_hash') != req_hash:
            return 'conflict', None
        return 'replay', cached

    row = IdempotencyKey.query.filter_by(user_id=user_id, scope=scope, key=key).first()
    if row:
        if row.request_hash != req_hash:
            return 'conflict', None
        stored = {
            'request_hash': row.request_hash,
            'status': row.response_status,
            'body': json.loads(row.response_body) if row.response_body else {},
        }
        cache_set_json(redis_key, stored, IDEMPOTENCY_TTL_SECONDS)
        return 'replay', stored

    return 'new', req_hash


def save_idempotency(
    user_id: int,
    scope: str,
    key: str,
    request_hash: str,
    status_code: int,
    body: dict,
) -> None:
    """Persist idempotency record in DB and Redis."""
    body_json = json.dumps(body, default=str)
    row = IdempotencyKey(
        user_id=user_id,
        scope=scope,
        key=key,
        request_hash=request_hash,
        response_status=status_code,
        response_body=body_json,
    )
    db.session.add(row)
    db.session.commit()

    cache_set_json(
        f'idem:{user_id}:{scope}:{key}',
        {'request_hash': request_hash, 'status': status_code, 'body': body},
        IDEMPOTENCY_TTL_SECONDS,
    )
