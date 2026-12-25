"""Tests for timeouts, Redis circuit breakers, idempotency keys, and serverless job queue (SOS priority + DLQ)."""
import time
from datetime import date, timedelta
from unittest.mock import MagicMock, patch

from app.extensions import db
from app.job_queue import (
    enqueue_job,
    list_dead_letter_jobs,
    process_job_execution,
    retry_dead_letter_job,
)
from app.models import BackgroundJob, Booking, TaxiDriver, User
from app.resilience import TIMEOUTS, CircuitBreaker
from app.webhooks import compute_webhook_signature


def test_external_api_timeouts_are_bounded_tuples():
    for service, pair in TIMEOUTS.items():
        assert isinstance(pair, tuple) and len(pair) == 2, f'{service} timeout must be (connect, read)'
        connect_t, read_t = pair
        assert 0 < connect_t <= 3.0
        assert 0 < read_t <= 8.0


def test_circuit_breaker_opens_and_uses_weather_stub(app):
    app.config['REDIS_URL'] = 'redis://localhost:6379/0'
    store = {}

    mock_redis = MagicMock()
    mock_redis.get.side_effect = lambda k: store.get(k)
    mock_redis.setex.side_effect = lambda k, ttl, v: store.__setitem__(k, v)
    mock_redis.incr.side_effect = lambda k: store.__setitem__(k, str(int(store.get(k, 0)) + 1)) or int(store[k])
    mock_redis.delete.side_effect = lambda *ks: [store.pop(k, None) for k in ks]

    with patch('app.resilience._get_redis_client', return_value=mock_redis):
        cb = CircuitBreaker('weather', failure_threshold=2, recovery_timeout=60)
        assert cb.allow_request() is True
        cb.record_failure()
        assert cb.allow_request() is True
        cb.record_failure()
        assert cb.get_state() == 'open'
        assert cb.allow_request() is False

        cb.record_success()
        assert cb.get_state() == 'closed'


def test_booking_idempotency_prevents_double_booking(app, client):
    traveler = User(name='Idem User', email='idem_book@example.com', role='tourist')
    taxi = TaxiDriver(
        name='Idem Driver', vehicle_type='SUV', district='Nainital',
        rate_per_day=3000, status='live', verified=True, is_available=True,
    )
    db.session.add_all([traveler, taxi])
    db.session.commit()

    with client.session_transaction() as sess:
        sess['_user_id'] = str(traveler.id)
        sess['_fresh'] = True

    start = (date.today() + timedelta(days=4)).strftime('%Y-%m-%d')
    headers = {'Idempotency-Key': 'booking-retry-key-001'}
    form_data = {'start_date': start, 'guests': '2', 'advance_amount': '1000'}

    r1 = client.post(f'/taxis/{taxi.id}/book', data=form_data, headers=headers, follow_redirects=False)
    assert r1.status_code == 302
    assert Booking.query.filter_by(user_id=traveler.id).count() == 1

    # Duplicate retry with same Idempotency-Key must NOT create a second booking
    r2 = client.post(f'/taxis/{taxi.id}/book', data=form_data, headers=headers, follow_redirects=False)
    assert r2.status_code == 302
    assert Booking.query.filter_by(user_id=traveler.id).count() == 1

    # Reusing same key with different payload must return 409 Conflict
    r3 = client.post(
        f'/taxis/{taxi.id}/book',
        data={'start_date': start, 'guests': '5', 'advance_amount': '1000'},
        headers=headers,
    )
    assert r3.status_code == 409


def test_job_queue_retries_dlq_and_sos_priority(app, client):
    # 1. Normal job retries with backoff and lands in dead_letter after max_attempts
    j_norm = enqueue_job('ai_itinerary', {'days': 3}, idempotency_key='ai-job-1', max_attempts=2)
    assert j_norm.priority == 'normal'
    assert j_norm.status == 'queued'

    # Idempotent duplicate enqueue returns same job
    j_dup = enqueue_job('ai_itinerary', {'days': 3}, idempotency_key='ai-job-1', max_attempts=2)
    assert j_dup.id == j_norm.id

    def _always_fail(_payload):
        raise RuntimeError('Upstream timeout')

    j1 = process_job_execution(j_norm.id, _always_fail)
    assert j1.status == 'retrying'
    assert j1.next_retry_at is not None

    j2 = process_job_execution(j_norm.id, _always_fail)
    assert j2.status == 'dead_letter'
    assert len(list_dead_letter_jobs()) == 1

    # Retry from DLQ
    requeued = retry_dead_letter_job(j_norm.id)
    assert requeued.status == 'queued'
    assert requeued.attempts == 0

    # 2. SOS job always gets high priority
    j_sos = enqueue_job('sos_dispatch', {'alert_id': 99}, priority='normal')
    assert j_sos.priority == 'high'

    # 3. Signed job callback executes and completes job
    app.config['WEBHOOK_SIGNING_SECRET'] = 'cb-secret-123'
    body = f'{{"job_id": {j_sos.id}}}'.encode()
    ts = str(int(time.time()))
    sig = compute_webhook_signature(body, ts, 'cb-secret-123')
    cb_resp = client.post(
        '/jobs/callback',
        data=body,
        content_type='application/json',
        headers={'X-Signature': f'sha256={sig}', 'X-Timestamp': ts},
    )
    assert cb_resp.status_code == 200
    assert db.session.get(BackgroundJob, j_sos.id).status == 'completed'
