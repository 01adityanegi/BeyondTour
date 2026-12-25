"""Phase A tests: Argon2id hashing + legacy rehash, cookie hardening, session rotation, CSP headers."""
from werkzeug.security import generate_password_hash

from app.extensions import db
from app.models import User


def test_argon2id_password_hashing_and_legacy_rehash(app, client):
    # 1. New passwords use Argon2id
    u = User(name='Argon User', email='argon@example.com', role='tourist')
    u.set_password('MountainPass!23')
    assert u.password_hash.startswith('$argon2id$')
    assert u.check_password('MountainPass!23') is True
    assert u.check_password('WrongPass') is False

    # 2. Legacy Werkzeug hash verifies and transparently upgrades on login
    legacy = User(
        name='Legacy User',
        email='legacy@example.com',
        role='tourist',
        password_hash=generate_password_hash('LegacyPass!23'),
    )
    db.session.add_all([u, legacy])
    db.session.commit()
    assert not legacy.password_hash.startswith('$argon2id$')

    resp = client.post(
        '/auth/login',
        data={'login_type': 'email', 'email': 'legacy@example.com', 'password': 'LegacyPass!23'},
        follow_redirects=False,
    )
    assert resp.status_code == 302
    refreshed = User.query.filter_by(email='legacy@example.com').first()
    assert refreshed.password_hash.startswith('$argon2id$')


def test_session_rotation_on_login(app, client):
    u = User(name='Rotate User', email='rotate@example.com', role='tourist')
    u.set_password('RotatePass!23')
    db.session.add(u)
    db.session.commit()

    with client.session_transaction() as sess:
        sess['pre_login_marker'] = 'stale-value'

    resp = client.post(
        '/auth/login',
        data={'login_type': 'email', 'email': 'rotate@example.com', 'password': 'RotatePass!23', 'remember': 'on'},
        follow_redirects=False,
    )
    assert resp.status_code == 302

    with client.session_transaction() as sess:
        assert 'pre_login_marker' not in sess
        assert sess.get('_user_id') == str(u.id)


def test_security_headers_and_csp(client):
    resp = client.get('/health/live')
    assert resp.status_code == 200
    assert resp.headers.get('X-Content-Type-Options') == 'nosniff'
    assert resp.headers.get('X-Frame-Options') == 'DENY'
    assert resp.headers.get('Referrer-Policy') == 'strict-origin-when-cross-origin'
    assert 'Content-Security-Policy' in resp.headers
    assert "object-src 'none'" in resp.headers['Content-Security-Policy']
    assert "frame-ancestors 'none'" in resp.headers['Content-Security-Policy']
