"""Phase B tests: RBAC permission matrix, ownership guards, Maps key split, SQL allowlist."""
import pytest
from werkzeug.exceptions import Forbidden

from app.extensions import db
from app.models import Hotel, User
from app.rbac import (
    ALL_ROLES,
    PERMISSION_MATRIX,
    assert_owner_or_admin,
    has_permission,
    require_permission,
    require_roles,
)
from app.sql_safety import allowlisted_sort


def test_rbac_permission_matrix_deny_by_default():
    # Unknown permissions are always denied
    for role in ALL_ROLES:
        u = User(name=role, email=f'{role}@example.com', role=role)
        assert has_permission(u, 'unknown:action') is False

    # Unauthenticated / suspended users are always denied
    anon = type('Anon', (), {'is_authenticated': False, 'role': 'admin'})()
    assert has_permission(anon, 'admin:panel') is False

    suspended_admin = User(name='Susp', email='susp@example.com', role='admin', is_active_account=False)
    # Simulate authenticated flag
    assert has_permission(suspended_admin, 'admin:panel') is False


def test_rbac_matrix_across_all_roles(app):
    expected_admin_only = {'admin:panel', 'feature_flags:manage'}
    for role in ALL_ROLES:
        u = User(name=role, email=f'{role}_m@example.com', role=role)
        db.session.add(u)
    db.session.commit()

    for role in ALL_ROLES:
        u = User.query.filter_by(email=f'{role}_m@example.com').first()
        for perm, allowed_roles in PERMISSION_MATRIX.items():
            assert has_permission(u, perm) is (role in allowed_roles)
        if role != 'admin':
            for p in expected_admin_only:
                assert has_permission(u, p) is False


def test_rbac_decorators_and_ownership_guard(app):
    owner = User(name='Owner', email='owner_rbac@example.com', role='hotel_owner')
    other = User(name='Other', email='other_rbac@example.com', role='hotel_owner')
    admin = User(name='Admin', email='admin_rbac@example.com', role='admin')
    db.session.add_all([owner, other, admin])
    db.session.commit()

    @app.route('/_test_rbac_hotel')
    @require_roles('hotel_owner', 'admin')
    @require_permission('hotel:manage')
    def _test_rbac_hotel():
        return {'ok': True}

    c_other = app.test_client()
    with c_other.session_transaction() as sess:
        sess['_user_id'] = str(other.id)
        sess['_fresh'] = True
    assert c_other.get('/_test_rbac_hotel').status_code == 200

    # Ownership check: other cannot access owner's record, admin can
    with app.test_request_context('/'):
        from flask_login import login_user
        login_user(owner)
        assert_owner_or_admin(owner.id)
        login_user(other)
        with pytest.raises(Forbidden):
            assert_owner_or_admin(owner.id)
        login_user(admin)
        assert_owner_or_admin(owner.id)


def test_maps_key_split_never_exposes_server_key(app, client):
    app.config['GOOGLE_MAPS_BROWSER_KEY'] = 'browser-restricted-key'
    app.config['GOOGLE_MAPS_SERVER_KEY'] = 'super-secret-server-maps-key'
    app.config['GOOGLE_MAPS_API_KEY'] = 'super-secret-server-maps-key'

    resp = client.get('/plan/route')
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert 'super-secret-server-maps-key' not in body


def test_sql_allowlisted_sort_rejects_injection():
    sort_map = {
        'price_asc': (Hotel.price_min.asc(),),
        'price_desc': (Hotel.price_min.desc(),),
    }
    res = allowlisted_sort("price_min; DROP TABLE users;--", sort_map, 'price_asc')
    assert res == sort_map['price_asc']
