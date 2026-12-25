"""Phase C tests: TOTP 2FA, hashed recovery codes, mandatory admin/tourism_board 2FA, Google OAuth 2FA gate."""
import json
from unittest.mock import MagicMock, patch

import pyotp

from app.extensions import db
from app.models import User
from app.two_factor import generate_totp_secret


def test_admin_and_tourism_board_require_2fa_enrollment(app, client):
    for role in ('admin', 'tourism_board'):
        u = User(name=f'{role} User', email=f'{role}_2fa@example.com', role=role)
        u.set_password('StrongPass!23')
        db.session.add(u)
    db.session.commit()

    for role in ('admin', 'tourism_board'):
        c = app.test_client()
        resp = c.post(
            '/auth/login',
            data={'login_type': 'email', 'email': f'{role}_2fa@example.com', 'password': 'StrongPass!23'},
            follow_redirects=False,
        )
        assert resp.status_code == 302
        assert '/auth/2fa/setup' in resp.headers['Location']
        with c.session_transaction() as sess:
            assert '_user_id' not in sess
            assert 'pending_2fa_user_id' in sess


def test_totp_setup_verify_and_one_time_recovery_code(app, client):
    admin = User(name='Admin 2FA', email='admin_totp@example.com', role='admin')
    admin.set_password('StrongPass!23')
    db.session.add(admin)
    db.session.commit()

    # 1. Login triggers 2FA setup
    resp = client.post(
        '/auth/login',
        data={'login_type': 'email', 'email': 'admin_totp@example.com', 'password': 'StrongPass!23'},
        follow_redirects=False,
    )
    assert '/auth/2fa/setup' in resp.headers['Location']

    # 2. Load setup page to get secret in session
    setup_get = client.get('/auth/2fa/setup')
    assert setup_get.status_code == 200
    with client.session_transaction() as sess:
        secret = sess['pending_totp_secret']

    # 3. Submit valid TOTP code -> activates 2FA & renders recovery codes
    valid_code = pyotp.TOTP(secret).now()
    setup_post = client.post('/auth/2fa/setup', data={'code': valid_code})
    assert setup_post.status_code == 200

    refreshed = User.query.filter_by(email='admin_totp@example.com').first()
    assert refreshed.two_factor_enabled is True
    assert refreshed.totp_secret == secret
    stored_hashes = json.loads(refreshed.two_factor_recovery_codes)
    assert len(stored_hashes) == 8
    assert all(h.startswith('$argon2id$') for h in stored_hashes)

    # Extract one plaintext recovery code from rendered HTML
    body = setup_post.get_data(as_text=True)
    import re
    codes = re.findall(r'>([0-9A-F]{4}-[0-9A-F]{4})<', body)
    assert len(codes) == 8
    first_code = codes[0]

    # 4. New client logs in -> redirected to /auth/2fa/verify
    from flask import g
    g.pop('_login_user', None)
    c2 = app.test_client()
    r2 = c2.post(
        '/auth/login',
        data={'login_type': 'email', 'email': 'admin_totp@example.com', 'password': 'StrongPass!23'},
        follow_redirects=False,
    )
    assert '/auth/2fa/verify' in r2.headers['Location']

    # Invalid code rejected
    bad = c2.post('/auth/2fa/verify', data={'code': '000000'})
    assert bad.status_code == 401

    # Valid recovery code succeeds and is consumed (one-time)
    ok = c2.post('/auth/2fa/verify', data={'code': first_code}, follow_redirects=False)
    assert ok.status_code == 302
    assert len(json.loads(User.query.get(admin.id).two_factor_recovery_codes)) == 7

    # Reusing the same recovery code fails
    g.pop('_login_user', None)
    c3 = app.test_client()
    c3.post(
        '/auth/login',
        data={'login_type': 'email', 'email': 'admin_totp@example.com', 'password': 'StrongPass!23'},
    )
    reuse = c3.post('/auth/2fa/verify', data={'code': first_code})
    assert reuse.status_code == 401


def test_google_oauth_enforces_2fa_for_enrolled_user(app, client):
    app.config['GOOGLE_CLIENT_ID'] = 'mock-id'
    app.config['GOOGLE_CLIENT_SECRET'] = 'mock-secret'

    secret = generate_totp_secret()
    user = User(
        name='OAuth 2FA User',
        email='oauth2fa@example.com',
        role='tourist',
        auth_provider='google',
        google_sub='sub-2fa-1',
        two_factor_enabled=True,
        totp_secret=secret,
    )
    db.session.add(user)
    db.session.commit()

    with client.session_transaction() as sess:
        sess['google_oauth_state'] = 'st-2fa'

    token_resp = MagicMock(ok=True)
    token_resp.json.return_value = {'access_token': 'tok'}
    userinfo_resp = MagicMock(ok=True)
    userinfo_resp.json.return_value = {
        'sub': 'sub-2fa-1',
        'email': 'oauth2fa@example.com',
        'email_verified': True,
        'name': 'OAuth 2FA User',
    }

    with patch('app.blueprints.auth.routes.requests.post', return_value=token_resp), \
         patch('app.blueprints.auth.routes.requests.get', return_value=userinfo_resp):
        resp = client.get('/auth/google/callback?state=st-2fa&code=c1', follow_redirects=False)

    assert resp.status_code == 302
    assert '/auth/2fa/verify' in resp.headers['Location']
    with client.session_transaction() as sess:
        assert '_user_id' not in sess
        assert sess['pending_2fa_user_id'] == user.id

    verify_resp = client.post(
        '/auth/2fa/verify',
        data={'code': pyotp.TOTP(secret).now()},
        follow_redirects=False,
    )
    assert verify_resp.status_code == 302
    with client.session_transaction() as sess:
        assert sess.get('_user_id') == str(user.id)


def test_mandatory_2fa_cannot_be_disabled_by_admin(app, client):
    admin = User(
        name='Admin Locked',
        email='admin_locked@example.com',
        role='admin',
        two_factor_enabled=True,
        totp_secret=generate_totp_secret(),
    )
    db.session.add(admin)
    db.session.commit()

    with client.session_transaction() as sess:
        sess['_user_id'] = str(admin.id)
        sess['_fresh'] = True

    resp = client.post('/auth/2fa/disable')
    assert resp.status_code == 403
    assert User.query.get(admin.id).two_factor_enabled is True
