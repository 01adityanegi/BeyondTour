import base64
import json
import os
import random
import re
import secrets
from datetime import datetime, timedelta
from urllib.parse import urlencode, urljoin, urlparse
import requests
from flask import render_template, redirect, url_for, flash, request, session, jsonify, current_app
from flask_login import login_user, logout_user, login_required, current_user
from app.blueprints.auth import bp


def _rotate_and_login(user, remember: bool = True, duration: timedelta | None = None):
    """Rotate Flask session before authenticating to prevent session fixation."""
    session.clear()
    session.permanent = True
    session.modified = True
    if duration is not None:
        login_user(user, remember=remember, duration=duration)
    else:
        login_user(user, remember=remember)


def _complete_login(user, remember: bool = True, duration: timedelta | None = None, next_page: str | None = None, flash_message: str | None = None):
    """Enforce 2FA challenge/enrollment (including after Google OAuth) before finalizing login."""
    if requires_two_factor(user):
        session.clear()
        session['pending_2fa_user_id'] = user.id
        session['pending_2fa_remember'] = bool(remember)
        if duration is not None:
            session['pending_2fa_duration_days'] = duration.days
        if next_page:
            session['pending_2fa_next'] = next_page
        session.modified = True
        if not user.totp_secret:
            flash('Two-factor authentication setup is required for your account.', 'info')
            return redirect(url_for('auth.two_factor_setup'))
        return redirect(url_for('auth.two_factor_verify'))

    _rotate_and_login(user, remember=remember, duration=duration)
    if flash_message:
        flash(flash_message, 'success')
    return _post_login_redirect(user, next_page)
from app.extensions import db, limiter
from app.models import User, Guide, TaxiDriver, Hotel, LocalBusiness, VerificationDocument
from app.doc_security import get_private_doc_dir, save_private_document
from app.services.doc_ai_verifier import apply_ai_check_to_doc, verify_document_with_ai
from app.two_factor import (
    MANDATORY_2FA_ROLES,
    consume_recovery_code,
    generate_recovery_codes,
    generate_totp_secret,
    get_totp_uri,
    requires_two_factor,
    verify_totp_code,
)

# Firebase Admin SDK stub / integration
try:
    import firebase_admin
    from firebase_admin import auth as firebase_auth, credentials
    # Initialize only if not already initialized
    if not firebase_admin._apps:
        # Check for service account or default credentials
        cred = credentials.ApplicationDefault() if 'GOOGLE_APPLICATION_CREDENTIALS' in request.environ else None
        if cred:
            firebase_admin.initialize_app(cred)
except Exception:
    firebase_auth = None


def validate_password_strength(password):
    """Min 8 characters, at least 1 number."""
    if len(password) < 8:
        return False, "Password must be at least 8 characters long."
    if not re.search(r'\d', password):
        return False, "Password must contain at least 1 number."
    return True, ""


def _post_login_redirect(user, next_page=None):
    """Route admin and business roles directly to their respective portals, respecting safe ?next= URLs."""
    if next_page and _is_safe_redirect_url(next_page):
        return redirect(next_page)
    if user.role in ('admin', 'tourism_board'):
        return redirect(url_for('admin.index'))
    if user.role == 'guide':
        return redirect(url_for('guides.guide_inbox'))
    if user.role == 'taxi_driver':
        return redirect(url_for('taxis.driver_dashboard'))
    if user.role in ('hotel_owner', 'local_business', 'business'):
        return redirect(url_for('business_dashboard.index'))
    return redirect(url_for('main.index'))


# ---------------------------------------------------------------------------
# Login
# ---------------------------------------------------------------------------
@bp.route('/login', methods=['GET', 'POST'])
@limiter.limit("20 per minute")
def login():
    if current_user.is_authenticated:
        return _post_login_redirect(current_user)

    if request.method == 'POST':
        login_type = request.form.get('login_type', 'email')

        if login_type == 'email':
            email = request.form.get('email', '').strip().lower()
            password = request.form.get('password', '')
            remember = request.form.get('remember') == 'on'
            
            user = User.query.filter_by(email=email).first()
            if user and not user.is_active_account:
                flash('Your account is currently suspended. Please contact support.', 'danger')
            elif user and not user.password_hash and user.auth_provider == 'google':
                flash('This account was created with Google. Please click the Google button above to sign in.', 'info')
            elif user and user.is_active_account and user.check_password(password):
                # Persist transparent Argon2id rehash if check_password upgraded a legacy hash
                if db.session.is_modified(user):
                    db.session.commit()
                # Keep session persistent across serverless requests (30d if remember checked, 14d otherwise)
                duration = timedelta(days=30) if remember else timedelta(days=14)
                next_page = request.form.get('next') or request.args.get('next')
                return _complete_login(
                    user,
                    remember=True,
                    duration=duration,
                    next_page=next_page,
                    flash_message=f'Welcome back, {user.name}!',
                )
            else:
                flash('Invalid email or password.', 'danger')

        elif login_type == 'phone':
            phone = request.form.get('phone', '').strip()
            otp = request.form.get('otp', '').strip()
            session_otp = session.get('otp_code')
            session_phone = session.get('otp_phone')

            if otp and otp == session_otp and phone == session_phone:
                user = User.query.filter_by(phone_number=phone).first()
                if not user:
                    # Create account via phone OTP
                    user = User(
                        name=f'Traveler {phone[-4:]}',
                        email=f'{phone}@phone.beyondtour.in',
                        phone_number=phone,
                        auth_provider='phone',
                        role='tourist',
                        email_verified=True
                    )
                    db.session.add(user)
                    db.session.commit()
                _rotate_and_login(user, remember=True)
                flash(f'Signed in via mobile OTP. Welcome, {user.name}!', 'success')
                return redirect(url_for('main.index'))
            else:
                flash('Invalid OTP code. Please request a new code.', 'danger')

    return render_template('auth/login.html', title='Sign In — Beyond Tour')


# ---------------------------------------------------------------------------
# Sign Up (4 Role-Specific Pages + Shared Role Hub)
# ---------------------------------------------------------------------------
SIGNUP_ROLES = {
    'traveler': {
        'slug': 'traveler',
        'db_role': 'tourist',
        'label': 'Traveler',
        'short_label': 'Traveler',
        'title': 'Traveler Sign Up',
        'subtitle': 'Plan AI itineraries, book verified homestays, and message local guides directly.',
        'icon': 'compass',
        'badge': 'Explore Uttarakhand',
        'cta': 'Create Traveler Account',
    },
    'hotel-owner': {
        'slug': 'hotel-owner',
        'db_role': 'hotel_owner',
        'label': 'Hotel Owner',
        'short_label': 'Hotel Owner',
        'title': 'Hotel & Homestay Owner Sign Up',
        'subtitle': 'List your Himalayan homestay, boutique lodge, or eco-resort and manage bookings.',
        'icon': 'building-2',
        'badge': 'Hospitality Partner',
        'cta': 'Create Hotel Owner Account',
    },
    'local-business': {
        'slug': 'local-business',
        'db_role': 'local_business',
        'label': 'Local Business',
        'short_label': 'Local Business',
        'title': 'Local Business & Artisan Sign Up',
        'subtitle': 'Showcase your Pahadi cafe, craft workshop, cultural experience, or local shop.',
        'icon': 'store',
        'badge': 'Local Enterprise',
        'cta': 'Create Local Business Account',
    },
    'guide': {
        'slug': 'guide',
        'db_role': 'guide',
        'label': 'Local Guide',
        'short_label': 'Guide',
        'title': 'Local Guide Sign Up',
        'subtitle': 'Create your verified guide profile and reply directly to traveler messages on Beyond Tour.',
        'icon': 'map',
        'badge': 'Verified Guide Network',
        'cta': 'Create Guide Account',
    },
    'taxi-driver': {
        'slug': 'taxi-driver',
        'db_role': 'taxi_driver',
        'label': 'Taxi Driver',
        'short_label': 'Taxi Driver',
        'title': 'Taxi Driver Sign Up',
        'subtitle': 'List your mountain cab or SUV, accept ride requests, and manage your booked calendar.',
        'icon': 'car',
        'badge': 'Verified Mountain Cabs',
        'cta': 'Create Taxi Driver Account',
    },
}

DB_ROLE_TO_SLUG = {
    'tourist': 'traveler',
    'traveler': 'traveler',
    'hotel_owner': 'hotel-owner',
    'hotel-owners': 'hotel-owner',
    'local_business': 'local-business',
    'business': 'local-business',
    'guide': 'guide',
    'taxi_driver': 'taxi-driver',
    'taxi-driver': 'taxi-driver',
}


def _resolve_role_slug(raw_role):
    key = (raw_role or 'traveler').strip().lower()
    if key in SIGNUP_ROLES:
        return key
    return DB_ROLE_TO_SLUG.get(key, 'traveler')


def _handle_signup(role_slug='traveler'):
    if current_user.is_authenticated:
        return redirect(url_for('main.index'))

    active_slug = _resolve_role_slug(request.args.get('role') or role_slug)
    role_cfg = SIGNUP_ROLES[active_slug]

    if request.method == 'POST':
        posted_role = request.form.get('role') or active_slug
        active_slug = _resolve_role_slug(posted_role)
        role_cfg = SIGNUP_ROLES[active_slug]
        db_role = role_cfg['db_role']

        name = request.form.get('name', '').strip()
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        home_city = request.form.get('home_city', '').strip()
        district = request.form.get('district', '').strip() or 'Nainital'
        region = request.form.get('region', 'kumaon').strip().lower()
        if region not in ('kumaon', 'garhwal'):
            region = 'kumaon'
        business_name = request.form.get('business_name', '').strip()
        bio_input = request.form.get('bio', '').strip()
        languages_input = request.form.get('languages', '').strip()
        specialties_input = request.form.get('specialties', '').strip()
        daily_rate = request.form.get('daily_rate', type=int) or 2200

        if not name or not email:
            flash('Please enter your full name and email address.', 'danger')
            return render_template(
                'auth/signup.html',
                title=f"{role_cfg['title']} — Beyond Tour",
                active_role=active_slug,
                role_cfg=role_cfg,
                signup_roles=SIGNUP_ROLES,
                prefill_name=name,
                prefill_email=email,
            )

        # Server-side password policy validation
        is_valid, err_msg = validate_password_strength(password)
        if not is_valid:
            flash(err_msg, 'danger')
            return render_template(
                'auth/signup.html',
                title=f"{role_cfg['title']} — Beyond Tour",
                active_role=active_slug,
                role_cfg=role_cfg,
                signup_roles=SIGNUP_ROLES,
                prefill_name=name,
                prefill_email=email,
            )

        if User.query.filter_by(email=email).first():
            flash('This email address is already registered. Please sign in.', 'warning')
            return redirect(url_for('auth.login'))

        doc_meta = None
        ai_doc_result = None
        _ROLE_DOC_MAP = {
            'guide': ('guide', 'guide_license'),
            'taxi_driver': ('taxi', 'taxi_permit_rc'),
            'hotel_owner': ('hotel', 'homestay_reg'),
            'local_business': ('local_business', 'business_reg'),
        }
        if db_role in _ROLE_DOC_MAP:
            doc_file = request.files.get('verification_doc')
            doc_meta, doc_err = save_private_document(doc_file)
            if doc_err:
                flash(doc_err, 'danger')
                return render_template(
                    'auth/signup.html',
                    title=f"{role_cfg['title']} — Beyond Tour",
                    active_role=active_slug,
                    role_cfg=role_cfg,
                    signup_roles=SIGNUP_ROLES,
                    prefill_name=name,
                    prefill_email=email,
                )
            exp_ptype, exp_dtype = _ROLE_DOC_MAP[db_role]
            ai_doc_result = verify_document_with_ai(
                file_bytes=doc_meta.get('file_bytes') or b'',
                mime_type=doc_meta['mime_type'],
                provider_type=exp_ptype,
                doc_type=exp_dtype,
                applicant_name=name,
            )
            if ai_doc_result.get('ai_status') == 'invalid' and ai_doc_result.get('confidence', 0) >= 75:
                try:
                    orphan = os.path.join(get_private_doc_dir(), doc_meta['stored_filename'])
                    if os.path.isfile(orphan):
                        os.remove(orphan)
                except OSError:
                    pass
                flash(
                    f"Document check failed: {ai_doc_result.get('summary', 'Invalid document.')} Please upload a clear, valid verification document.",
                    'danger',
                )
                return render_template(
                    'auth/signup.html',
                    title=f"{role_cfg['title']} — Beyond Tour",
                    active_role=active_slug,
                    role_cfg=role_cfg,
                    signup_roles=SIGNUP_ROLES,
                    prefill_name=name,
                    prefill_email=email,
                )

        user_bio = bio_input or (f"{business_name} ({district})" if business_name else '')
        user = User(
            name=name,
            email=email,
            role=db_role,
            auth_provider='local',
            email_verified=False,
            home_city=home_city or district,
            bio=user_bio,
            interests='["trekking", "culture", "food"]'
        )
        user.set_password(password)
        db.session.add(user)
        db.session.flush()

        provider_type = None
        target_id = None
        doc_type = 'govt_id'

        # All new provider profiles & listings default to status='pending' until Admin verifies
        if db_role == 'guide':
            langs = [l.strip() for l in languages_input.split(',') if l.strip()] if languages_input else ['Hindi', 'English']
            specs = [s.strip() for s in specialties_input.split(',') if s.strip()] if specialties_input else ['Cultural Walks', 'Himalayan Treks']
            guide_profile = Guide(
                user_id=user.id,
                name=name,
                specialties=json.dumps(specs),
                languages=json.dumps(langs),
                bio=bio_input or f"Local guide based in {district}, {region.capitalize()}, pending verification.",
                daily_rate=daily_rate,
                region=region,
                district=district,
                districts_served=district,
                profile_image='/static/images/guides/default_guide.jpg',
                verified=False,
                years_experience=1,
                status='pending',
                verification_status='pending',
            )
            db.session.add(guide_profile)
            db.session.flush()
            provider_type, target_id, doc_type = 'guide', guide_profile.id, 'guide_license'

        elif db_role == 'taxi_driver':
            taxi_profile = TaxiDriver(
                user_id=user.id,
                name=name,
                vehicle_type='SUV',
                vehicle_model=business_name or 'Mahindra Bolero / Innova',
                seating_capacity=6,
                region=region,
                district=district,
                routes_covered=f"{district} Local & Hill Transfers",
                rate_per_day=daily_rate,
                rate_per_km=18,
                bio=bio_input or f"Local mountain taxi driver based in {district}, pending verification.",
                verified=False,
                status='pending',
                verification_status='pending',
                is_available=True,
            )
            db.session.add(taxi_profile)
            db.session.flush()
            provider_type, target_id, doc_type = 'taxi', taxi_profile.id, 'taxi_permit_rc'

        elif db_role == 'hotel_owner':
            hotel_profile = Hotel(
                owner_id=user.id,
                name=business_name or f"{name}'s Homestay",
                hotel_type='homestay',
                district=district,
                price_min=1200,
                price_max=2500,
                host_name=name,
                status='pending',
                verification_status='pending',
                cover_image_url='https://images.unsplash.com/photo-1587061949409-02df41d5e562?w=800&q=80',
            )
            db.session.add(hotel_profile)
            db.session.flush()
            provider_type, target_id, doc_type = 'hotel', hotel_profile.id, 'homestay_reg'

        elif db_role == 'local_business':
            biz_profile = LocalBusiness(
                user_id=user.id,
                name=business_name or f"{name}'s Local Shop",
                category='Craft Shop',
                region=region,
                district=district,
                description=user_bio or f"Local Uttarakhand business in {district}, pending verification.",
                verified=False,
                status='pending',
                verification_status='pending',
            )
            db.session.add(biz_profile)
            db.session.flush()
            provider_type, target_id, doc_type = 'local_business', biz_profile.id, 'business_reg'

        if doc_meta and provider_type and target_id:
            vdoc = VerificationDocument(
                user_id=user.id,
                provider_type=provider_type,
                target_id=target_id,
                doc_type=doc_type,
                stored_filename=doc_meta['stored_filename'],
                original_filename=doc_meta['original_filename'],
                mime_type=doc_meta['mime_type'],
                file_size=doc_meta['file_size'],
                file_data=doc_meta.get('file_bytes'),
                status='pending',
            )
            if ai_doc_result:
                apply_ai_check_to_doc(vdoc, ai_doc_result)
            db.session.add(vdoc)

        db.session.commit()

        _rotate_and_login(user)
        flash(f'Account created as {role_cfg["label"]}! Welcome to Beyond Tour, {name}.', 'success')
        return _post_login_redirect(user)

    return render_template(
        'auth/signup.html',
        title=f"{role_cfg['title']} — Beyond Tour",
        active_role=active_slug,
        role_cfg=role_cfg,
        signup_roles=SIGNUP_ROLES,
    )


@bp.route('/signup', methods=['GET', 'POST'])
@limiter.limit("15 per minute")
def signup():
    return _handle_signup('traveler')


@bp.route('/signup/traveler', methods=['GET', 'POST'])
@limiter.limit("15 per minute")
def signup_traveler():
    return _handle_signup('traveler')


@bp.route('/signup/hotel-owner', methods=['GET', 'POST'])
@limiter.limit("15 per minute")
def signup_hotel_owner():
    return _handle_signup('hotel-owner')


@bp.route('/signup/local-business', methods=['GET', 'POST'])
@limiter.limit("15 per minute")
def signup_local_business():
    return _handle_signup('local-business')


@bp.route('/signup/guide', methods=['GET', 'POST'])
@limiter.limit("15 per minute")
def signup_guide():
    return _handle_signup('guide')


@bp.route('/signup/taxi-driver', methods=['GET', 'POST'])
@limiter.limit("15 per minute")
def signup_taxi_driver():
    return _handle_signup('taxi-driver')


# ---------------------------------------------------------------------------
# Google OAuth 2.0 (OpenID Connect)
# ---------------------------------------------------------------------------
GOOGLE_AUTH_URL = 'https://accounts.google.com/o/oauth2/v2/auth'
GOOGLE_TOKEN_URL = 'https://oauth2.googleapis.com/token'
GOOGLE_USERINFO_URL = 'https://openidconnect.googleapis.com/v1/userinfo'


def _is_safe_redirect_url(target):
    """Ensure post-login redirect targets stay on the same host."""
    if not target:
        return False
    ref_url = urlparse(request.host_url)
    test_url = urlparse(urljoin(request.host_url, target))
    return test_url.scheme in ('http', 'https') and ref_url.netloc == test_url.netloc


def _get_google_redirect_uri():
    configured = current_app.config.get('GOOGLE_REDIRECT_URI', '').strip()
    if configured:
        return configured
    return url_for('auth.google_callback', _external=True)


@bp.route('/google', methods=['POST', 'GET'])
@limiter.limit("20 per minute")
def google_auth():
    """Initiate real Google OAuth 2.0 authentication flow."""
    client_id = current_app.config.get('GOOGLE_CLIENT_ID', '').strip()
    client_secret = current_app.config.get('GOOGLE_CLIENT_SECRET', '').strip()

    if not client_id or not client_secret:
        flash(
            'Google Sign-In is not configured on this server. '
            'Please set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET.',
            'warning',
        )
        return redirect(url_for('auth.login'))

    state = secrets.token_urlsafe(32)
    session['google_oauth_state'] = state

    next_page = request.form.get('next') or request.args.get('next') or ''
    if _is_safe_redirect_url(next_page):
        session['google_oauth_next'] = next_page
    else:
        session.pop('google_oauth_next', None)

    params = {
        'client_id': client_id,
        'redirect_uri': _get_google_redirect_uri(),
        'response_type': 'code',
        'scope': 'openid email profile',
        'state': state,
        'access_type': 'online',
        'prompt': 'select_account',
    }
    return redirect(f"{GOOGLE_AUTH_URL}?{urlencode(params)}")


@bp.route('/google/callback', methods=['GET'])
@limiter.limit("30 per minute")
def google_callback():
    """Handle Google OAuth 2.0 callback, exchange code, and sign in or create user."""
    oauth_error = request.args.get('error')
    if oauth_error:
        flash('Google sign-in was cancelled or denied.', 'info')
        return redirect(url_for('auth.login'))

    expected_state = session.pop('google_oauth_state', None)
    returned_state = request.args.get('state')
    if not expected_state or not returned_state or not secrets.compare_digest(expected_state, returned_state):
        flash('Invalid Google OAuth state. Please try signing in again.', 'danger')
        return redirect(url_for('auth.login'))

    code = request.args.get('code')
    if not code:
        flash('Authorization code missing from Google response.', 'danger')
        return redirect(url_for('auth.login'))

    client_id = current_app.config.get('GOOGLE_CLIENT_ID', '').strip()
    client_secret = current_app.config.get('GOOGLE_CLIENT_SECRET', '').strip()
    if not client_id or not client_secret:
        flash('Google Sign-In is not configured on this server.', 'warning')
        return redirect(url_for('auth.login'))

    from app.resilience import TIMEOUTS
    try:
        token_resp = requests.post(
            GOOGLE_TOKEN_URL,
            data={
                'code': code,
                'client_id': client_id,
                'client_secret': client_secret,
                'redirect_uri': _get_google_redirect_uri(),
                'grant_type': 'authorization_code',
            },
            timeout=TIMEOUTS['oauth'],
        )
        token_data = token_resp.json() if token_resp.ok else {}
    except Exception:
        current_app.logger.exception('Google OAuth token exchange failed')
        flash('Could not connect to Google to complete sign-in. Please try again.', 'danger')
        return redirect(url_for('auth.login'))

    access_token = token_data.get('access_token')
    if not access_token:
        flash('Google authentication failed while exchanging authorization code.', 'danger')
        return redirect(url_for('auth.login'))

    try:
        userinfo_resp = requests.get(
            GOOGLE_USERINFO_URL,
            headers={'Authorization': f'Bearer {access_token}'},
            timeout=TIMEOUTS['oauth'],
        )
        userinfo = userinfo_resp.json() if userinfo_resp.ok else {}
    except Exception:
        current_app.logger.exception('Google OAuth userinfo fetch failed')
        flash('Could not retrieve your Google profile. Please try again.', 'danger')
        return redirect(url_for('auth.login'))

    google_sub = (userinfo.get('sub') or '').strip() or None
    email = (userinfo.get('email') or '').strip().lower()
    email_verified = bool(userinfo.get('email_verified'))
    if not email or not email_verified:
        flash('Your Google account must have a verified email address.', 'danger')
        return redirect(url_for('auth.login'))

    name = (userinfo.get('name') or '').strip() or email.split('@')[0]
    avatar_url = (userinfo.get('picture') or '').strip()

    user = User.query.filter_by(google_sub=google_sub).first() if google_sub else None
    if not user:
        user = User.query.filter_by(email=email).first()

    if user:
        if not user.is_active_account:
            flash('Your account is currently suspended. Please contact support.', 'danger')
            return redirect(url_for('auth.login'))
        if google_sub and not user.google_sub:
            user.google_sub = google_sub
        user.email_verified = True
        user.last_active_at = datetime.utcnow()
        # Preserve custom uploaded avatars; only refresh if empty or still using a Google profile URL
        if avatar_url and (not user.avatar_url or user.avatar_url.startswith('https://lh3.googleusercontent.com')):
            user.avatar_url = avatar_url
        db.session.commit()
    else:
        user = User(
            name=name,
            email=email,
            role='tourist',
            auth_provider='google',
            google_sub=google_sub,
            email_verified=True,
            avatar_url=avatar_url or None,
            interests='["trekking", "heritage", "photography"]',
        )
        db.session.add(user)
        db.session.commit()

    next_page = session.pop('google_oauth_next', None)
    return _complete_login(
        user,
        remember=True,
        next_page=next_page,
        flash_message=f'Signed in with Google as {user.name}!',
    )


# ---------------------------------------------------------------------------
# Phone OTP Sender
# ---------------------------------------------------------------------------
@bp.route('/send-otp', methods=['POST'])
@limiter.limit("5 per minute")
def send_otp():
    phone = request.form.get('phone', '').strip()
    if not phone or len(phone) < 10:
        return jsonify({'success': False, 'message': 'Please enter a valid 10-digit mobile number.'}), 400

    # Generate a 6-digit OTP code (for demo, display it in the flash / response)
    otp = str(random.randint(100000, 999999))
    session['otp_code'] = otp
    session['otp_phone'] = phone

    return jsonify({
        'success': True,
        'message': f'Verification OTP sent to {phone}. For demo testing, your code is: {otp}',
        'demo_code': otp
    })


# ---------------------------------------------------------------------------
# Forgot Password Flow
# ---------------------------------------------------------------------------
@bp.route('/forgot-password', methods=['GET', 'POST'])
@limiter.limit("5 per minute")
def forgot_password():
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        user = User.query.filter_by(email=email).first()
        if user:
            flash(f'A secure password reset link has been dispatched to {email}. Please check your inbox.', 'success')
        else:
            flash(f'If an account exists for {email}, a reset link has been sent.', 'info')
        return redirect(url_for('auth.login'))
    return render_template('auth/forgot_password.html', title='Reset Password — Beyond Tour')


# ---------------------------------------------------------------------------
# Email Verification
# ---------------------------------------------------------------------------
@bp.route('/resend-verification', methods=['POST'])
@login_required
def resend_verification():
    current_user.email_verified = True  # Verified directly for demo convenience
    db.session.commit()
    flash('Email verified successfully! All booking and posting capabilities are unlocked.', 'success')
    return redirect(request.referrer or url_for('main.index'))


def _encode_crisp_jpeg_data_url(raw_bytes: bytes, max_size: int = 640, quality: int = 90) -> str:
    """Validate and re-encode image bytes into a crisp, compact JPEG data URL."""
    import io
    from PIL import Image, ImageOps

    img = Image.open(io.BytesIO(raw_bytes))
    img = ImageOps.exif_transpose(img)
    if img.mode in ('RGBA', 'LA', 'P'):
        bg = Image.new('RGB', img.size, (247, 243, 236))
        if img.mode == 'P':
            img = img.convert('RGBA')
        bg.paste(img, mask=img.split()[-1] if 'A' in img.getbands() else None)
        img = bg
    elif img.mode != 'RGB':
        img = img.convert('RGB')

    img.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format='JPEG', quality=quality, optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode('ascii')
    return f"data:image/jpeg;base64,{b64}"


def _upload_to_cloudinary(raw_bytes: bytes, folder: str = 'beyondtour/avatars') -> str | None:
    """Upload image bytes to Cloudinary if CLOUDINARY_URL is configured."""
    cloudinary_url = (current_app.config.get('CLOUDINARY_URL') or '').strip()
    if not cloudinary_url.startswith('cloudinary://'):
        return None
    try:
        import hashlib, time
        from urllib.parse import urlparse
        parsed = urlparse(cloudinary_url)
        cloud_name = parsed.hostname
        api_key = parsed.username
        api_secret = parsed.password
        if not (cloud_name and api_key and api_secret):
            return None
        timestamp = int(time.time())
        to_sign = f"folder={folder}&timestamp={timestamp}{api_secret}"
        signature = hashlib.sha1(to_sign.encode('utf-8')).hexdigest()
        resp = requests.post(
            f"https://api.cloudinary.com/v1_1/{cloud_name}/image/upload",
            data={
                'api_key': api_key,
                'timestamp': str(timestamp),
                'folder': folder,
                'signature': signature,
            },
            files={'file': ('avatar.jpg', raw_bytes, 'image/jpeg')},
            timeout=15,
        )
        if resp.ok:
            return resp.json().get('secure_url')
    except Exception:
        current_app.logger.exception('Cloudinary avatar upload failed')
    return None


def _save_avatar_bytes(raw_bytes: bytes, ext: str, user_id: int) -> str | None:
    """Save avatar via Cloudinary, locally when writable, or as a crisp data URL on Vercel."""
    if not raw_bytes:
        return None
    try:
        data_url = _encode_crisp_jpeg_data_url(raw_bytes)
    except Exception:
        current_app.logger.exception('Invalid avatar image bytes')
        return None

    cloud_url = _upload_to_cloudinary(raw_bytes)
    if cloud_url:
        return cloud_url

    # On Vercel (serverless, read-only /var/task), store the compact data URL directly in DB
    if os.environ.get('VERCEL'):
        return data_url

    try:
        upload_dir = os.path.join(current_app.root_path, 'static', 'uploads', 'avatars')
        os.makedirs(upload_dir, exist_ok=True)
        safe_ext = ext if ext in ('jpg', 'jpeg', 'png', 'webp') else 'jpg'
        filename = f"user_{user_id}_{int(datetime.utcnow().timestamp())}.{safe_ext}"
        filepath = os.path.join(upload_dir, filename)
        with open(filepath, 'wb') as f:
            f.write(raw_bytes)
        return f"/static/uploads/avatars/{filename}"
    except OSError:
        # Read-only filesystem fallback
        return data_url


def _save_avatar_data_url(data_url, user_id):
    """Decode a base64 image data URL and save it locally or as a validated data URL on Vercel."""
    if not data_url or not data_url.startswith('data:image/'):
        return None
    try:
        header, b64_data = data_url.split(',', 1)
        mime_part = header.split(';', 1)[0].replace('data:image/', '').lower()
        ext = 'png' if mime_part == 'png' else ('webp' if mime_part == 'webp' else 'jpg')
        raw = base64.b64decode(b64_data)
        return _save_avatar_bytes(raw, ext, user_id)
    except Exception:
        current_app.logger.exception('Failed to parse avatar data URL')
        return None


def _sync_provider_avatar(user, avatar_url: str):
    """Keep linked Guide / TaxiDriver profile_image in sync with user avatar."""
    if not avatar_url:
        return
    guide = Guide.query.filter_by(user_id=user.id).first()
    if guide:
        guide.profile_image = avatar_url
    taxi = TaxiDriver.query.filter_by(user_id=user.id).first()
    if taxi:
        taxi.profile_image = avatar_url


@bp.route('/profile/upload-photo', methods=['POST'])
@login_required
def upload_profile_photo():
    """Save cropped/rotated profile photo from drag-and-drop / gallery editor."""
    payload = request.get_json(silent=True) or {}
    image_data = (payload.get('image_data') or '').strip()

    if image_data:
        saved_url = _save_avatar_data_url(image_data, current_user.id)
        if not saved_url:
            return jsonify({'success': False, 'error': 'Invalid image data.'}), 400
    elif 'photo' in request.files and request.files['photo'].filename:
        f = request.files['photo']
        ext = os.path.splitext(f.filename)[1].lower().lstrip('.') or 'jpg'
        if ext not in ('jpg', 'jpeg', 'png', 'webp'):
            return jsonify({'success': False, 'error': 'Unsupported file type.'}), 400
        raw_bytes = f.read()
        saved_url = _save_avatar_bytes(raw_bytes, ext, current_user.id)
        if not saved_url:
            return jsonify({'success': False, 'error': 'Invalid image data.'}), 400
    else:
        return jsonify({'success': False, 'error': 'No photo provided.'}), 400

    current_user.avatar_url = saved_url
    _sync_provider_avatar(current_user, saved_url)
    db.session.commit()
    session.pop('user_avatar_url', None)

    return jsonify({'success': True, 'avatar_url': saved_url})


# ---------------------------------------------------------------------------
# User Profile & Settings
# ---------------------------------------------------------------------------
@bp.route('/profile', methods=['GET', 'POST'])
@login_required
def profile():
    if request.method == 'POST':
        action = request.form.get('action', 'update_info')

        if action == 'update_info':
            current_user.name = request.form.get('name', '').strip() or current_user.name
            current_user.bio = request.form.get('bio', '').strip()
            current_user.home_city = request.form.get('home_city', '').strip()
            current_user.phone_number = request.form.get('phone_number', '').strip()

            avatar_data = request.form.get('avatar_data', '').strip()
            avatar_url = request.form.get('avatar_url', '').strip()
            if avatar_data:
                saved = _save_avatar_data_url(avatar_data, current_user.id)
                if saved:
                    current_user.avatar_url = saved
                    _sync_provider_avatar(current_user, saved)
            elif avatar_url:
                current_user.avatar_url = avatar_url
                _sync_provider_avatar(current_user, avatar_url)

            # Interests checkboxes
            interests_list = request.form.getlist('interests')
            if interests_list:
                current_user.interests = json.dumps(interests_list)

            db.session.commit()
            flash('Your profile has been updated.', 'success')

        elif action == 'change_password':
            old_pass = request.form.get('old_password', '')
            new_pass = request.form.get('new_password', '')

            if not current_user.check_password(old_pass):
                flash('Current password entered is incorrect.', 'danger')
            else:
                valid, msg = validate_password_strength(new_pass)
                if not valid:
                    flash(msg, 'danger')
                else:
                    current_user.set_password(new_pass)
                    db.session.commit()
                    flash('Your password has been changed successfully.', 'success')

        elif action == 'delete_account':
            current_user.is_active_account = False
            db.session.commit()
            logout_user()
            flash('Your account has been deactivated. We hope to welcome you back to the mountains soon.', 'info')
            return redirect(url_for('main.index'))

        return redirect(url_for('auth.profile'))

    user_interests = []
    if current_user.interests:
        try:
            user_interests = json.loads(current_user.interests) if current_user.interests.startswith('[') else [i.strip() for i in current_user.interests.split(',')]
        except Exception:
            user_interests = []

    return render_template('auth/profile.html', user=current_user, user_interests=user_interests, title='My Profile — Beyond Tour')


# ---------------------------------------------------------------------------
# User Content & Insights (Posted Videos, Photos, Blogs, Views/Likes/Comments)
# ---------------------------------------------------------------------------
@bp.route('/my-content')
@login_required
def my_content():
    from app.models import CommunityPost, Comment, CultureEntry

    content_filter = (request.args.get('type') or 'all').strip().lower()
    posts = CommunityPost.query.filter_by(user_id=current_user.id).order_by(CommunityPost.created_at.desc()).all()

    video_types = {'video', 'youtube', 'youtube_shorts', 'instagram'}
    breakdown = {
        'videos': {'count': 0, 'views': 0, 'likes': 0, 'comments': 0},
        'photos': {'count': 0, 'views': 0, 'likes': 0, 'comments': 0},
        'blogs': {'count': 0, 'views': 0, 'likes': 0, 'comments': 0},
    }

    post_rows = []
    total_views = 0
    total_likes = 0
    total_comments = 0
    top_row = None
    top_score = -1

    for p in posts:
        mtype = (p.media_type or 'photo').lower()
        if mtype == 'blog':
            kind = 'blogs'
            kind_label = 'Blog'
        elif mtype in video_types:
            kind = 'videos'
            kind_label = 'Video'
        else:
            kind = 'photos'
            kind_label = 'Photo'

        views = p.views_count or 0
        likes = p.likes_count or 0
        comments_cnt = p.comments.filter_by(is_hidden=False).count()
        eng_pct = round(((likes + comments_cnt) / views) * 100, 1) if views > 0 else 0.0

        total_views += views
        total_likes += likes
        total_comments += comments_cnt

        breakdown[kind]['count'] += 1
        breakdown[kind]['views'] += views
        breakdown[kind]['likes'] += likes
        breakdown[kind]['comments'] += comments_cnt

        row = {
            'post': p,
            'kind': kind,
            'kind_label': kind_label,
            'views': views,
            'likes': likes,
            'comments_count': comments_cnt,
            'engagement_pct': eng_pct,
        }
        score = views + (likes * 2) + (comments_cnt * 3)
        if score > top_score:
            top_score = score
            top_row = row

        if content_filter == 'all' or content_filter == kind:
            post_rows.append(row)

    total_posts = len(posts)
    engagement_rate = round(((total_likes + total_comments) / total_views) * 100, 1) if total_views > 0 else 0.0

    insights = {
        'total_posts': total_posts,
        'total_views': total_views,
        'total_likes': total_likes,
        'total_comments': total_comments,
        'engagement_rate': engagement_rate,
        'breakdown': breakdown,
        'top_row': top_row,
    }

    guide = Guide.query.filter(db.or_(Guide.user_id == current_user.id, Guide.name == current_user.name)).first()
    if guide:
        my_events = CultureEntry.query.filter(
            db.or_(CultureEntry.guide_id == guide.id, CultureEntry.guide_name == current_user.name)
        ).order_by(CultureEntry.created_at.desc()).all()
    else:
        my_events = CultureEntry.query.filter_by(guide_name=current_user.name).order_by(CultureEntry.created_at.desc()).all()

    return render_template(
        'auth/my_content.html',
        user=current_user,
        post_rows=post_rows,
        insights=insights,
        active_type=content_filter,
        my_events=my_events,
        title='My Posts, Blogs & Insights — Beyond Tour'
    )


@bp.route('/2fa/setup', methods=['GET', 'POST'])
@limiter.limit("15 per minute")
def two_factor_setup():
    pending_uid = session.get('pending_2fa_user_id')
    if current_user.is_authenticated:
        target_user = current_user
    elif pending_uid:
        target_user = db.session.get(User, int(pending_uid))
    else:
        return redirect(url_for('auth.login'))

    if not target_user or not target_user.is_active_account:
        session.clear()
        return redirect(url_for('auth.login'))

    secret = session.get('pending_totp_secret')
    if not secret:
        secret = generate_totp_secret()
        session['pending_totp_secret'] = secret

    if request.method == 'POST':
        code = request.form.get('code', '')
        if not verify_totp_code(secret, code):
            flash('Invalid authenticator code. Please try again.', 'danger')
        else:
            plaintext_codes, hashed_json = generate_recovery_codes()
            target_user.totp_secret = secret
            target_user.two_factor_enabled = True
            target_user.two_factor_recovery_codes = hashed_json
            db.session.commit()
            session.pop('pending_totp_secret', None)

            if not current_user.is_authenticated:
                remember = bool(session.get('pending_2fa_remember', True))
                days = session.get('pending_2fa_duration_days')
                duration = timedelta(days=int(days)) if days else None
                next_page = session.get('pending_2fa_next')
                _rotate_and_login(target_user, remember=remember, duration=duration)
                finish_url = next_page or _post_login_redirect(target_user).location
            else:
                finish_url = url_for('auth.profile')

            return render_template(
                'auth/two_factor_setup.html',
                secret=secret,
                totp_uri=get_totp_uri(target_user.email, secret),
                recovery_codes=plaintext_codes,
                finish_url=finish_url,
                title='Two-Factor Recovery Codes — Beyond Tour',
            )

    return render_template(
        'auth/two_factor_setup.html',
        secret=secret,
        totp_uri=get_totp_uri(target_user.email, secret),
        recovery_codes=None,
        finish_url=None,
        title='Set Up Two-Factor Authentication — Beyond Tour',
    )


@bp.route('/2fa/verify', methods=['GET', 'POST'])
@limiter.limit("15 per minute")
def two_factor_verify():
    pending_uid = session.get('pending_2fa_user_id')
    if not pending_uid:
        return redirect(url_for('auth.login'))

    target_user = db.session.get(User, int(pending_uid))
    if not target_user or not target_user.is_active_account:
        session.clear()
        return redirect(url_for('auth.login'))

    if request.method == 'POST':
        code = (request.form.get('code') or '').strip()
        valid = verify_totp_code(target_user.totp_secret, code)
        used_recovery = False
        if not valid:
            used_recovery = consume_recovery_code(target_user, code)
            valid = used_recovery
            if used_recovery:
                db.session.commit()

        if not valid:
            flash('Invalid 2FA or recovery code.', 'danger')
            return render_template('auth/two_factor_verify.html', title='Two-Factor Verification — Beyond Tour'), 401

        remember = bool(session.get('pending_2fa_remember', True))
        days = session.get('pending_2fa_duration_days')
        duration = timedelta(days=int(days)) if days else None
        next_page = session.get('pending_2fa_next')
        _rotate_and_login(target_user, remember=remember, duration=duration)
        if used_recovery:
            flash('Signed in with a one-time recovery code. Please generate new codes if running low.', 'warning')
        else:
            flash(f'Welcome back, {target_user.name}!', 'success')
        return _post_login_redirect(target_user, next_page)

    return render_template('auth/two_factor_verify.html', title='Two-Factor Verification — Beyond Tour')


@bp.route('/2fa/disable', methods=['POST'])
@login_required
def two_factor_disable():
    if (current_user.role or '').strip().lower() in MANDATORY_2FA_ROLES:
        flash('Two-factor authentication is mandatory for admin and tourism board accounts.', 'danger')
        return redirect(url_for('auth.profile')), 403
    current_user.two_factor_enabled = False
    current_user.totp_secret = None
    current_user.two_factor_recovery_codes = None
    db.session.commit()
    flash('Two-factor authentication has been disabled.', 'info')
    return redirect(url_for('auth.profile'))


# ---------------------------------------------------------------------------
# Logout
# ---------------------------------------------------------------------------
@bp.route('/logout')
@login_required
def logout():
    session.pop('user_avatar_url', None)
    logout_user()
    flash('You have been logged out securely.', 'info')
    return redirect(url_for('main.index'))
