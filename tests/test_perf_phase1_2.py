"""Performance Phase 1 & 2 tests: query-count assertions (no N+1) for listings, feed, inbox, dashboards."""
from contextlib import contextmanager
from datetime import date, timedelta

from sqlalchemy import event

from app.extensions import db
from app.models import (
    Booking,
    CommunityPost,
    Guide,
    GuideMessage,
    Hotel,
    TaxiDriver,
    TaxiMessage,
    User,
)


@contextmanager
def count_queries(engine):
    counts = {'n': 0}

    def _before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith('SELECT'):
            counts['n'] += 1

    event.listen(engine, 'before_cursor_execute', _before_cursor_execute)
    try:
        yield counts
    finally:
        event.remove(engine, 'before_cursor_execute', _before_cursor_execute)


def test_listings_query_counts_constant(app, client):
    # Baseline with 2 items each
    for i in range(2):
        db.session.add(Hotel(name=f'StayA {i}', district='Nainital', price_min=1200, status='live'))
        db.session.add(Guide(name=f'GuideA {i}', district='Almora', daily_rate=2000, status='live', verified=True))
        db.session.add(TaxiDriver(name=f'TaxiA {i}', district='Nainital', rate_per_day=2800, status='live', verified=True))
    db.session.commit()

    with count_queries(db.engine) as q_h2:
        assert client.get('/hotels/').status_code == 200
    with count_queries(db.engine) as q_g2:
        assert client.get('/guides/').status_code == 200
    with count_queries(db.engine) as q_t2:
        assert client.get('/taxis/').status_code == 200

    # Add 8 more items each (total 10) -> query count must not grow linearly with N
    for i in range(8):
        db.session.add(Hotel(name=f'StayB {i}', district='Nainital', price_min=1400, status='live'))
        db.session.add(Guide(name=f'GuideB {i}', district='Almora', daily_rate=2200, status='live', verified=True))
        db.session.add(TaxiDriver(name=f'TaxiB {i}', district='Nainital', rate_per_day=3000, status='live', verified=True))
    db.session.commit()

    with count_queries(db.engine) as q_h10:
        assert client.get('/hotels/').status_code == 200
    with count_queries(db.engine) as q_g10:
        assert client.get('/guides/').status_code == 200
    with count_queries(db.engine) as q_t10:
        assert client.get('/taxis/').status_code == 200

    assert q_h10['n'] - q_h2['n'] <= 2
    assert q_g10['n'] - q_g2['n'] <= 2
    assert q_t10['n'] - q_t2['n'] <= 2


def test_inboxes_and_dashboard_query_counts_constant(app):
    driver_user = User(name='Driver Inb', email='drv_inb@example.com', role='taxi_driver')
    guide_user = User(name='Guide Inb', email='gde_inb@example.com', role='guide')
    db.session.add_all([driver_user, guide_user])
    db.session.flush()

    taxi = TaxiDriver(user_id=driver_user.id, name='Driver Inb', district='Nainital', status='live')
    guide = Guide(user_id=guide_user.id, name='Guide Inb', district='Almora', status='live')
    db.session.add_all([taxi, guide])
    db.session.flush()

    def _add_records(start_idx, count):
        travs = [User(name=f'Trav {i}', email=f'trav_inb_{i}@example.com', role='tourist') for i in range(start_idx, start_idx + count)]
        db.session.add_all(travs)
        db.session.flush()
        for i, t in enumerate(travs):
            db.session.add(TaxiMessage(
                taxi_id=taxi.id, traveler_id=t.id, sender_id=t.id, sender_role='traveler', message=f'Hi taxi {i}',
            ))
            db.session.add(GuideMessage(
                guide_id=guide.id, traveler_id=t.id, sender_id=t.id, sender_role='traveler', message=f'Hi guide {i}',
            ))
            db.session.add(Booking(
                user_id=t.id, target_type='taxi', target_id=taxi.id,
                check_in=date.today() + timedelta(days=2), check_out=date.today() + timedelta(days=3),
                total_amount=5000, status='confirmed',
            ))
        db.session.commit()

    _add_records(0, 2)

    c_drv = app.test_client()
    with c_drv.session_transaction() as sess:
        sess['_user_id'] = str(driver_user.id)
        sess['_fresh'] = True

    with count_queries(db.engine) as q_dash2:
        assert c_drv.get('/taxis/dashboard').status_code == 200
    with count_queries(db.engine) as q_tinb2:
        assert c_drv.get('/taxis/inbox').status_code == 200

    from flask import g
    g.pop('_login_user', None)
    c_gde = app.test_client()
    with c_gde.session_transaction() as sess:
        sess['_user_id'] = str(guide_user.id)
        sess['_fresh'] = True
    with count_queries(db.engine) as q_ginb2:
        assert c_gde.get('/guides/inbox').status_code == 200

    # Add 8 more travelers/messages/bookings (total 10)
    _add_records(2, 8)

    g.pop('_login_user', None)
    with count_queries(db.engine) as q_dash10:
        assert c_drv.get('/taxis/dashboard').status_code == 200
    with count_queries(db.engine) as q_tinb10:
        assert c_drv.get('/taxis/inbox').status_code == 200

    g.pop('_login_user', None)
    with count_queries(db.engine) as q_ginb10:
        assert c_gde.get('/guides/inbox').status_code == 200

    assert q_dash10['n'] - q_dash2['n'] <= 2
    assert q_tinb10['n'] - q_tinb2['n'] <= 2
    assert q_ginb10['n'] - q_ginb2['n'] <= 2


def test_community_feed_bounded_queries(app, client):
    u = User(name='Feed Author', email='feed_auth@example.com', role='tourist')
    db.session.add(u)
    db.session.flush()
    for i in range(5):
        db.session.add(CommunityPost(user_id=u.id, content=f'Post {i}', district_tag='Almora'))
    db.session.commit()

    with count_queries(db.engine) as qc:
        assert client.get('/community/').status_code == 200
    assert qc['n'] <= 15
