"""Phase 1 tests: health endpoints, structured JSON logging, and PII/secret redaction."""
import json
import logging
from io import StringIO
from unittest.mock import MagicMock, patch

from app.logging_utils import (
    REDACTED,
    RedactingJsonFormatter,
    redact_mapping,
    redact_string,
)


def test_health_live(client):
    resp = client.get('/health/live')
    assert resp.status_code == 200
    assert resp.get_json() == {'status': 'ok'}
    assert 'X-Request-ID' in resp.headers


def test_health_ready_db_ok_redis_skipped(client):
    resp = client.get('/health/ready')
    assert resp.status_code == 200
    data = resp.get_json()
    assert data['status'] == 'ok'
    assert data['checks'] == {'database': 'ok', 'redis': 'skipped'}


def test_health_ready_with_redis_ok(app, client):
    app.config['REDIS_URL'] = 'redis://localhost:6379/0'
    mock_client = MagicMock()
    mock_client.ping.return_value = True
    with patch('redis.from_url', return_value=mock_client) as mock_from_url:
        resp = client.get('/health/ready')
    assert resp.status_code == 200
    assert resp.get_json() == {'status': 'ok', 'checks': {'database': 'ok', 'redis': 'ok'}}
    mock_from_url.assert_called_once()


def test_health_ready_redis_failure_no_secret_leak(app, client):
    app.config['REDIS_URL'] = 'redis://:super-secret-password@redis.internal:6379/0'
    with patch('redis.from_url', side_effect=ConnectionError('Auth failed for super-secret-password')):
        resp = client.get('/health/ready')
    assert resp.status_code == 503
    body = resp.get_data(as_text=True)
    assert 'super-secret-password' not in body
    assert resp.get_json() == {'status': 'degraded', 'checks': {'database': 'ok', 'redis': 'error'}}


def test_health_ready_requires_redis_when_configured(app, client):
    app.config['REDIS_URL'] = ''
    app.config['HEALTH_REQUIRE_REDIS'] = True
    resp = client.get('/health/ready')
    assert resp.status_code == 503
    assert resp.get_json() == {'status': 'degraded', 'checks': {'database': 'ok', 'redis': 'missing'}}


def test_structured_json_logging_and_request_id(app, client):
    stream = StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(RedactingJsonFormatter())
    app.logger.handlers.clear()
    app.logger.addHandler(handler)

    resp = client.get('/health/live', headers={'X-Request-ID': 'req-test-123'})
    assert resp.status_code == 200
    assert resp.headers.get('X-Request-ID') == 'req-test-123'

    lines = [line for line in stream.getvalue().strip().splitlines() if line]
    assert len(lines) >= 1
    entry = json.loads(lines[-1])
    assert entry['request_id'] == 'req-test-123'
    assert entry['method'] == 'GET'
    assert entry['route'] == '/health/live'
    assert entry['status'] == 200
    assert isinstance(entry['duration_ms'], (int, float))


def test_log_redaction_masks_sensitive_fields():
    msg = (
        "Login failed password=MySecret123 otp=987654 "
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.abc.def "
        "lat=30.0668 lng=79.0193 aadhaar=123456789012"
    )
    redacted = redact_string(msg)
    for secret in ('MySecret123', '987654', 'eyJhbGciOiJIUzI1NiJ9', '30.0668', '79.0193', '123456789012'):
        assert secret not in redacted
    assert REDACTED in redacted

    nested = redact_mapping({
        'user': 'aadi',
        'password': 'p1',
        'otp_code': '112233',
        'kyc_doc': 'A1234',
        'location': {'lat': 29.5, 'lng': 79.6},
    })
    assert nested['user'] == 'aadi'
    assert nested['password'] == REDACTED
    assert nested['otp_code'] == REDACTED
    assert nested['kyc_doc'] == REDACTED
    assert nested['location'] == REDACTED
