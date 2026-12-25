"""Phase 2 tests: runtime feature flags with safe defaults and Sentry PII scrubbing."""
from unittest.mock import patch

from app.extensions import db
from app.feature_flags import DEFAULT_FLAGS, get_all_flags, is_enabled, set_flag
from app.logging_utils import REDACTED
from app.models import User
from app.observability import init_sentry, scrub_sentry_event


def test_feature_flags_safe_defaults(app):
    for name, meta in DEFAULT_FLAGS.items():
        assert is_enabled(name) is bool(meta['default'])

    # Unknown flag falls back to provided default without crashing
    assert is_enabled('nonexistent_flag', default=False) is False
    assert is_enabled('nonexistent_flag', default=True) is True


def test_feature_flags_db_fallback_on_error(app):
    with patch('app.feature_flags.SiteContent.query') as mock_query:
        mock_query.filter_by.side_effect = RuntimeError('DB down')
        assert is_enabled('enable_sos_alerts') is True
        assert is_enabled('maintenance_mode') is False


def test_feature_flag_runtime_toggle_by_admin(app, client):
    admin = User(
        name='Admin User',
        email='admin_flags@example.com',
        role='admin',
    )
    admin.set_password('StrongPass123!')
    db.session.add(admin)
    db.session.commit()

    with client.session_transaction() as sess:
        sess['_user_id'] = str(admin.id)
        sess['_fresh'] = True

    resp = client.get('/admin/feature-flags')
    assert resp.status_code == 200
    assert resp.get_json()['flags']['enable_ai_trip_planner']['enabled'] is True

    resp = client.post(
        '/admin/feature-flags/enable_ai_trip_planner/toggle',
        json={'enabled': False},
    )
    assert resp.status_code == 200
    assert resp.get_json() == {'flag': 'enable_ai_trip_planner', 'enabled': False}
    assert is_enabled('enable_ai_trip_planner') is False

    all_flags = get_all_flags()
    assert all_flags['enable_ai_trip_planner']['source'] == 'db'

    # Restore
    set_flag('enable_ai_trip_planner', True)
    assert is_enabled('enable_ai_trip_planner') is True


def test_sentry_scrubs_pii_and_secrets():
    raw_event = {
        'user': {'id': 42, 'email': 'traveler@example.com', 'ip_address': '1.2.3.4', 'username': 'aadi'},
        'request': {
            'headers': {
                'Authorization': 'Bearer super-secret-jwt',
                'Cookie': 'session=abc123',
                'X-Request-ID': 'req-1',
            },
            'cookies': {'session': 'abc123'},
            'data': {
                'password': 'my-password',
                'otp_code': '654321',
                'lat': '30.1234',
                'aadhaar': '1234-5678-9012',
                'district': 'Almora',
            },
            'query_string': 'token=secret-token&district=Almora',
        },
        'extra': {'kyc_file': 'raw-bytes', 'note': 'ok'},
        'exception': {'values': [{'value': 'Failed with password=leakme'}]},
    }

    scrubbed = scrub_sentry_event(raw_event)
    assert scrubbed['user'] == {'id': 42}
    assert scrubbed['request']['headers']['Authorization'] == REDACTED
    assert scrubbed['request']['headers']['Cookie'] == REDACTED
    assert scrubbed['request']['headers']['X-Request-ID'] == 'req-1'
    assert scrubbed['request']['cookies'] == REDACTED
    assert scrubbed['request']['data']['password'] == REDACTED
    assert scrubbed['request']['data']['otp_code'] == REDACTED
    assert scrubbed['request']['data']['lat'] == REDACTED
    assert scrubbed['request']['data']['aadhaar'] == REDACTED
    assert scrubbed['request']['data']['district'] == 'Almora'
    assert 'secret-token' not in scrubbed['request']['query_string']
    assert scrubbed['extra']['kyc_file'] == REDACTED
    assert scrubbed['extra']['note'] == 'ok'
    assert 'leakme' not in scrubbed['exception']['values'][0]['value']


def test_sentry_init_skipped_without_dsn(app):
    app.config['SENTRY_DSN'] = ''
    assert init_sentry(app) is False
