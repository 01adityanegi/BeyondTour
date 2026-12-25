"""Phase 3 integration tests: auth, Google OAuth, roles, bookings, 10% fee, community, uploads, SOS."""
from datetime import date, timedelta
from io import BytesIO
from unittest.mock import MagicMock, patch

from PIL import Image

from app.extensions import db
from app.models import (
    AuditLog,
    Booking,
    CommunityPost,
    Guide,
    GuideMessage,
    SosAlert,
    TaxiDriver,
    TaxiMessage,
    User,
    VerificationDocument,
)
from app.payment_utils import compute_payment_breakdown


def _make_png_bytes() -> BytesIO:
    buf = BytesIO()
    Image.new('RGB', (16, 16), color=(22, 48, 43)).save(buf, format='PNG')
    buf.seek(0)
    return buf


def _make_pdf_bytes() -> BytesIO:
    return BytesIO(b'%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n')


def _login_user(client, user_id: int):
    with client.session_transaction() as sess:
        sess['_user_id'] = str(user_id)
        sess['_fresh'] = True


def test_signup_and_login_traveler(app, client):
    resp = client.post(
        '/auth/signup/traveler',
        data={
            'name': 'Aarav Rawat',
            'email': 'aarav@example.com',
            'password': 'StrongPassword123!',
            'confirm_password': 'StrongPassword123!',
            'district': 'Almora',
        },
        follow_redirects=False,
    )
    assert resp.status_code in (302, 200)
    user = User.query.filter_by(email='aarav@example.com').first()
    assert user is not None
    assert user.role == 'tourist'

    client.get('/auth/logout')
    login_resp = client.post(
        '/auth/login',
        data={
            'login_type': 'email',
            'email': 'aarav@example.com',
            'password': 'StrongPassword123!',
        },
        follow_redirects=False,
    )
    assert login_resp.status_code == 302


def test_signup_partner_roles_with_kyc_upload(app, client):
    role_endpoints = [
        ('/auth/signup/hotel-owner', 'hotel_owner', 'hotel_owner_1@example.com'),
        ('/auth/signup/local-business', 'local_business', 'local_biz_1@example.com'),
        ('/auth/signup/guide', 'guide', 'guide_1@example.com'),
        ('/auth/signup/taxi-driver', 'taxi_driver', 'taxi_1@example.com'),
    ]
    for path, expected_role, email in role_endpoints:
        client.get('/auth/logout')
        resp = client.post(
            path,
            data={
                'name': f'Partner {expected_role}',
                'email': email,
                'password': 'PartnerPass123!',
                'confirm_password': 'PartnerPass123!',
                'district': 'Nainital',
                'business_name': f'{expected_role} Co',
                'daily_rate': '2500',
                'verification_doc': (_make_pdf_bytes(), 'kyc.pdf'),
            },
            content_type='multipart/form-data',
            follow_redirects=False,
        )
        assert resp.status_code in (302, 200)
        u = User.query.filter_by(email=email).first()
        assert u is not None
        assert u.role == expected_role
        doc = VerificationDocument.query.filter_by(user_id=u.id).first()
        assert doc is not None
        assert doc.mime_type == 'application/pdf'


def test_google_oauth_callback_mocked(app, client):
    app.config['GOOGLE_CLIENT_ID'] = 'mock-google-client-id'
    app.config['GOOGLE_CLIENT_SECRET'] = 'mock-google-client-secret'

    with client.session_transaction() as sess:
        sess['google_oauth_state'] = 'state-xyz-123'

    token_resp = MagicMock(ok=True)
    token_resp.json.return_value = {'access_token': 'mock-access-token'}

    userinfo_resp = MagicMock(ok=True)
    userinfo_resp.json.return_value = {
        'sub': 'google-sub-9999',
        'email': 'guser@example.com',
        'email_verified': True,
        'name': 'Gaurav Joshi',
        'picture': 'https://example.com/avatar.png',
    }

    with patch('app.blueprints.auth.routes.requests.post', return_value=token_resp), \
         patch('app.blueprints.auth.routes.requests.get', return_value=userinfo_resp):
        resp = client.get(
            '/auth/google/callback?state=state-xyz-123&code=auth-code-1',
            follow_redirects=False,
        )

    assert resp.status_code == 302
    user = User.query.filter_by(google_sub='google-sub-9999').first()
    assert user is not None
    assert user.email == 'guser@example.com'
    assert user.auth_provider == 'google'


def test_role_access_controls(app, client):
    tourist = User(name='Tourist', email='t_role@example.com', role='tourist')
    tourist.set_password('Pass123!')
    driver = User(name='Driver', email='d_role@example.com', role='taxi_driver')
    driver.set_password('Pass123!')
    guide_user = User(name='Guide', email='g_role@example.com', role='guide')
    guide_user.set_password('Pass123!')
    db.session.add_all([tourist, driver, guide_user])
    db.session.commit()

    # Tourist blocked from admin and taxi dashboard
    from flask import g
    c_tourist = app.test_client()
    _login_user(c_tourist, tourist.id)
    assert c_tourist.get('/admin/feature-flags').status_code in (302, 403)
    assert c_tourist.get('/taxis/dashboard').status_code == 302

    # Taxi driver can access taxi dashboard
    g.pop('_login_user', None)
    c_driver = app.test_client()
    c_driver.post('/auth/login', data={'login_type': 'email', 'email': 'd_role@example.com', 'password': 'Pass123!'})
    resp_driver = c_driver.get('/taxis/dashboard')
    assert resp_driver.status_code == 200, f"Redirected to {resp_driver.headers.get('Location')}"

    # Guide can access guide inbox
    g.pop('_login_user', None)
    c_guide = app.test_client()
    c_guide.post('/auth/login', data={'login_type': 'email', 'email': 'g_role@example.com', 'password': 'Pass123!'})
    resp_guide = c_guide.get('/guides/inbox')
    assert resp_guide.status_code == 200, f"Redirected to {resp_guide.headers.get('Location')}"


def test_payment_breakdown_10_percent_fee():
    b = compute_payment_breakdown(total_amount=6400, requested_advance=1600)
    assert b['total_amount'] == 6400
    assert b['advance_amount'] == 1600
    assert b['commission_amount'] == 640
    assert b['net_payout'] == 5760
    assert b['remaining_amount'] == 4800
    assert b['is_valid_advance'] is True

    # Below minimum ₹500 should be invalid when total >= 500
    invalid_low = compute_payment_breakdown(total_amount=5000, requested_advance=200)
    assert invalid_low['is_valid_advance'] is False

    # Above 50% should be invalid
    invalid_high = compute_payment_breakdown(total_amount=5000, requested_advance=3000)
    assert invalid_high['is_valid_advance'] is False


def test_taxi_booking_fare_and_10_percent_fee(app, client):
    traveler = User(name='Booker', email='booker_taxi@example.com', role='tourist')
    traveler.set_password('Pass123!')
    taxi = TaxiDriver(
        name='Harish Bisht',
        vehicle_type='SUV',
        vehicle_model='Innova',
        seating_capacity=6,
        region='kumaon',
        district='Nainital',
        rate_per_day=3000,
        rate_per_km=18,
        status='live',
        verified=True,
        is_available=True,
    )
    db.session.add_all([traveler, taxi])
    db.session.commit()

    _login_user(client, traveler.id)
    start = date.today() + timedelta(days=5)
    end = start + timedelta(days=1)  # 2 days -> ₹6,000

    resp = client.post(
        f'/taxis/{taxi.id}/book',
        data={
            'start_date': start.strftime('%Y-%m-%d'),
            'end_date': end.strftime('%Y-%m-%d'),
            'guests': '4',
            'advance_amount': '1500',
            'pickup_drop': 'Kathgodam to Nainital',
        },
        follow_redirects=False,
    )
    assert resp.status_code == 302

    booking = Booking.query.filter_by(user_id=traveler.id, target_type='taxi', target_id=taxi.id).first()
    assert booking is not None
    assert booking.total_amount == 6000
    assert booking.advance_amount == 1500
    assert booking.commission_amount == 600  # 10%
    assert booking.net_payout == 5400        # 90%
    assert TaxiMessage.query.filter_by(taxi_id=taxi.id, traveler_id=traveler.id).count() == 1


def test_guide_booking_fare_and_10_percent_fee(app, client):
    traveler = User(name='Trekker', email='trekker_guide@example.com', role='tourist')
    traveler.set_password('Pass123!')
    guide = Guide(
        name='Mohan Negi',
        district='Uttarkashi',
        daily_rate=2500,
        status='live',
        verified=True,
    )
    db.session.add_all([traveler, guide])
    db.session.commit()

    _login_user(client, traveler.id)
    start = date.today() + timedelta(days=3)
    end = start + timedelta(days=2)  # 3 days -> ₹7,500

    resp = client.post(
        f'/guides/{guide.id}/book',
        data={
            'start_date': start.strftime('%Y-%m-%d'),
            'end_date': end.strftime('%Y-%m-%d'),
            'guests': '2',
            'advance_amount': '2000',
            'message': 'Dayara Bugyal trek',
        },
        follow_redirects=False,
    )
    assert resp.status_code == 302

    booking = Booking.query.filter_by(user_id=traveler.id, target_type='guide', target_id=guide.id).first()
    assert booking is not None
    assert booking.total_amount == 7500
    assert booking.advance_amount == 2000
    assert booking.commission_amount == 750
    assert booking.net_payout == 6750
    assert GuideMessage.query.filter_by(guide_id=guide.id, traveler_id=traveler.id).count() == 1


def test_community_upload_and_post_creation(app, client):
    traveler = User(name='Creator', email='creator@example.com', role='tourist')
    traveler.set_password('Pass123!')
    db.session.add(traveler)
    db.session.commit()

    _login_user(client, traveler.id)

    # Mock Cloudinary so upload-media never makes external network calls
    with patch('app.blueprints.community.routes._upload_community_cloudinary', return_value='https://cdn.example.com/mock.jpg'):
        upload_resp = client.post(
            '/community/upload-media',
            data={'file': (_make_png_bytes(), 'himalaya.png')},
            content_type='multipart/form-data',
        )
    assert upload_resp.status_code == 200
    payload = upload_resp.get_json()
    assert payload['status'] == 'success'
    assert payload['media_type'] == 'image'
    assert payload['url'] == 'https://cdn.example.com/mock.jpg'

    post_resp = client.post(
        '/community/post',
        data={
            'district_tag': 'Almora',
            'media_type': 'photo',
            'content': 'Sunrise at Kasar Devi!',
            'uploaded_media_url': payload['url'],
        },
        follow_redirects=False,
    )
    assert post_resp.status_code == 302
    post = CommunityPost.query.filter_by(user_id=traveler.id).first()
    assert post is not None
    assert post.district_tag == 'Almora'
    assert 'Kasar Devi' in post.content


def test_sos_trigger_and_rate_limit(app, client):
    traveler = User(name='Hiker', email='sos_hiker@example.com', role='tourist')
    traveler.set_password('Pass123!')
    db.session.add(traveler)
    db.session.commit()

    _login_user(client, traveler.id)

    for i in range(3):
        resp = client.post('/safety/sos', json={'lat': 30.0668, 'lng': 79.0193, 'district': 'Uttarkashi'})
        assert resp.status_code == 200
        assert resp.get_json()['ok'] is True

    # 4th SOS within 1 hour must NEVER be blocked (emergency alert still logged, SMS fan-out throttled)
    fourth_resp = client.post('/safety/sos', json={'lat': 30.0668, 'lng': 79.0193, 'district': 'Uttarkashi'})
    assert fourth_resp.status_code == 200
    assert fourth_resp.get_json()['ok'] is True
    assert fourth_resp.get_json()['sms_throttled'] is True
    assert SosAlert.query.filter_by(user_id=traveler.id).count() == 4
    assert AuditLog.query.filter_by(user_id=traveler.id, action='sos_trigger').count() == 4
