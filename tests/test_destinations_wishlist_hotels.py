"""Tests for destination wishlist toggles and nearby hotel card rendering."""
from app.extensions import db
from app.models import Destination, Hotel, User


def test_destination_cards_wishlist_and_detail_nearby_hotels(client, app):
    with app.app_context():
        dest = Destination(
            name='Naini Lake',
            slug='naini-lake',
            region='kumaon',
            district='Nainital',
            category='lake',
            description='Emerald mountain lake in Nainital.',
            featured=True,
        )
        db.session.add(dest)
        db.session.flush()

        hotel = Hotel(
            name='Hotel Lake View',
            hotel_type='hotel',
            district='Nainital',
            price_min=1800,
            price_max=2800,
            status='live',
            verification_status='verified',
            rating=4.6,
        )
        db.session.add(hotel)

        user = User(name='Traveler', email='traveler_wl@example.com', role='tourist')
        user.set_password('TravelPass123!')
        db.session.add(user)
        db.session.commit()
        dest_id = dest.id
        user_id = user.id

    with client.session_transaction() as sess:
        sess['_user_id'] = str(user_id)
        sess['_fresh'] = True

    # Toggle wishlist via HTMX pill
    resp_add = client.post(
        '/wishlist/toggle',
        data={'target_type': 'destination', 'target_id': dest_id, 'variant': 'pill'},
        headers={'HX-Request': 'true'},
    )
    assert resp_add.status_code == 200
    assert b'Saved in Wishlist' in resp_add.data

    # Destinations grid reflects saved state
    grid_resp = client.get('/destinations/')
    assert grid_resp.status_code == 200
    assert b'Naini Lake' in grid_resp.data
    assert b'Remove from wishlist' in grid_resp.data

    # Destination detail shows nearby hotel name, location, fixed thumbnail size, and saved wishlist state
    detail_resp = client.get(f'/destinations/{dest_id}')
    assert detail_resp.status_code == 200
    assert b'Hotel Lake View' in detail_resp.data
    assert b'Where to Stay Nearby in Nainital' in detail_resp.data
    assert b'w-20 h-20' in detail_resp.data
    assert b'w-18 h-18' not in detail_resp.data
    assert b'Saved in Wishlist' in detail_resp.data

    # Toggle again removes from wishlist
    resp_remove = client.post(
        '/wishlist/toggle',
        data={'target_type': 'destination', 'target_id': dest_id, 'variant': 'pill'},
        headers={'HX-Request': 'true'},
    )
    assert resp_remove.status_code == 200
    assert b'Save to Wishlist' in resp_remove.data
