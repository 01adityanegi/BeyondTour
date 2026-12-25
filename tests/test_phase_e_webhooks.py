"""Phase E tests: webhook raw-body HMAC signature, timestamp tolerance, and replay checks."""
import time

from app.webhooks import compute_webhook_signature, verify_webhook_signature


def test_webhook_valid_signature_and_replay_blocked():
    secret = 'whsec_test_secret_key'
    raw_body = b'{"event":"job.completed","job_id":"job_123"}'
    ts = str(int(time.time()))
    sig = compute_webhook_signature(raw_body, ts, secret)

    ok, err = verify_webhook_signature(raw_body, f'sha256={sig}', ts, secret)
    assert ok is True
    assert err is None

    # Exact replay must be rejected
    ok_replay, err_replay = verify_webhook_signature(raw_body, f'sha256={sig}', ts, secret)
    assert ok_replay is False
    assert 'Replay' in err_replay


def test_webhook_rejects_tampered_body_and_stale_timestamp():
    secret = 'whsec_test_secret_key'
    raw_body = b'{"event":"payment.captured","amount":1500}'
    ts = str(int(time.time()))
    sig = compute_webhook_signature(raw_body, ts, secret)

    # Tampered body
    ok_tampered, err_tampered = verify_webhook_signature(
        b'{"event":"payment.captured","amount":1}',
        sig,
        ts,
        secret,
    )
    assert ok_tampered is False
    assert 'signature' in err_tampered.lower()

    # Stale timestamp (> 5 min old)
    stale_ts = str(int(time.time()) - 600)
    stale_sig = compute_webhook_signature(raw_body, stale_ts, secret)
    ok_stale, err_stale = verify_webhook_signature(raw_body, stale_sig, stale_ts, secret)
    assert ok_stale is False
    assert 'timestamp' in err_stale.lower()
