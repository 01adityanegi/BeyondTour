"""Performance Phase 3, 4 & 5 tests: pagination, cursor pagination, NullPool, Redis cache & fallback, private headers."""
from unittest.mock import MagicMock, patch

from sqlalchemy.pool import NullPool

from app.cache import (
    CACHE_TTLS,
    cache_get_json,
    cache_invalidate_prefix,
    cache_set_json,
)
from app.extensions import db
from app.models import CommunityPost, TaxiDriver, TaxiMessage, User
from app.pagination import MAX_PAGE_SIZE, clamp_pagination
from app.services.crowd import compute_crowd_score, invalidate_cache
from config import build_engine_options


def test_pagination_clamping_max_page_size():
    assert clamp_pagination(0, 500) == (1, MAX_PAGE_SIZE)
    assert clamp_pagination(-3, 0) == (1, 1)
    assert clamp_pagination(2, 20) == (2, 20)


def test_cursor_pagination_community_feed_and_messages(app, client):
    u = User(name='Cursor User', email='cursor_u@example.com', role='tourist')
    d_user = User(name='Cursor Driver', email='cursor_d@example.com', role='taxi_driver')
    db.session.add_all([u, d_user])
    db.session.flush()

    for i in range(5):
        db.session.add(CommunityPost(user_id=u.id, content=f'Feed item {i}', district_tag='Almora'))

    taxi = TaxiDriver(user_id=d_user.id, name='Cursor Driver', district='Nainital', status='live')
    db.session.add(taxi)
    db.session.flush()

    for i in range(4):
        db.session.add(TaxiMessage(
            taxi_id=taxi.id, traveler_id=u.id, sender_id=u.id, sender_role='traveler', message=f'Msg {i}',
        ))
    db.session.commit()

    # Feed cursor page 1 (limit=2)
    r1 = client.get('/community/?format=json&limit=2')
    assert r1.status_code == 200
    d1 = r1.get_json()
    assert len(d1['items']) == 2
    assert d1['next_cursor'] is not None

    # Feed cursor page 2
    r2 = client.get(f"/community/?format=json&limit=2&cursor={d1['next_cursor']}")
    assert r2.status_code == 200
    d2 = r2.get_json()
    assert len(d2['items']) == 2
    assert d2['items'][0]['id'] < d1['items'][-1]['id']

    # Messages cursor pagination in taxi inbox
    from flask import g
    g.pop('_login_user', None)
    c_drv = app.test_client()
    with c_drv.session_transaction() as sess:
        sess['_user_id'] = str(d_user.id)
        sess['_fresh'] = True

    mr1 = c_drv.get(f'/taxis/inbox?traveler_id={u.id}&format=json&msg_limit=2')
    assert mr1.status_code == 200
    md1 = mr1.get_json()
    assert len(md1['items']) == 2
    assert md1['next_cursor'] is not None


def test_serverless_external_pooler_engine_options():
    assert build_engine_options('sqlite:///local.db') == {}
    pg_pooled = build_engine_options('postgresql://u:p@ep-pooler.neon.tech/db', use_external_pooler=True)
    assert pg_pooled['poolclass'] is NullPool
    pg_direct = build_engine_options('postgresql://u:p@localhost/db', use_external_pooler=False)
    assert pg_direct['pool_pre_ping'] is True


def test_redis_cache_set_get_invalidate_and_safe_fallback(app):
    # Safe fallback when Redis is unconfigured
    app.config['REDIS_URL'] = ''
    assert cache_get_json('destinations:all') is None
    assert cache_set_json('destinations:all', {'ok': True}, CACHE_TTLS['destinations']) is False

    # Safe fallback when Redis raises ConnectionError
    app.config['REDIS_URL'] = 'redis://localhost:6379/0'
    with patch('redis.from_url', side_effect=ConnectionError('Redis unreachable')):
        assert cache_get_json('crowd:1') is None
        assert cache_set_json('crowd:1', {'score': 20}, 300) is False
        # Crowd service still succeeds via DB/default fallback
        score = compute_crowd_score(1, 'Almora')
        assert 'score' in score

    # Valid Redis hit + invalidation
    mock_redis = MagicMock()
    mock_redis.get.return_value = '{"score": 42, "label": "Moderate"}'
    mock_redis.scan.return_value = (0, ['bt:crowd:1'])
    mock_redis.delete.return_value = 1
    with patch('redis.from_url', return_value=mock_redis):
        val = cache_get_json('crowd:1')
        assert val == {'score': 42, 'label': 'Moderate'}
        invalidate_cache(1)
        assert cache_invalidate_prefix('crowd:') == 1


def test_private_pages_never_cached_by_shared_caches(app, client):
    u = User(name='Private User', email='priv_cache@example.com', role='tourist')
    db.session.add(u)
    db.session.commit()

    # Unauthenticated private path still gets private, no-store
    r_priv_path = client.get('/my-trips/', follow_redirects=False)
    assert 'no-store' in (r_priv_path.headers.get('Cache-Control') or '')

    # Authenticated user on public path also gets private, no-store
    from flask import g
    g.pop('_login_user', None)
    with client.session_transaction() as sess:
        sess['_user_id'] = str(u.id)
        sess['_fresh'] = True
    r_auth = client.get('/destinations/')
    assert r_auth.status_code == 200
    assert 'no-store' in (r_auth.headers.get('Cache-Control') or '')
    assert 'Cookie' in (r_auth.headers.get('Vary') or '')
