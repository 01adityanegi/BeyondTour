import json
import os
from datetime import datetime, date, timedelta
from werkzeug.utils import secure_filename
from flask import render_template, request, redirect, url_for, flash, jsonify, abort, current_app
from flask_login import login_required, current_user
from sqlalchemy.orm import joinedload
from app.blueprints.taxis import bp
from app.extensions import db
from app.models import TaxiDriver, Booking, Review, TaxiMessage, User
from app.payment_utils import compute_payment_breakdown
from app.pagination import clamp_pagination, cursor_paginate_desc


def _get_taxi_for_user(user):
    taxi = TaxiDriver.query.filter_by(user_id=user.id).first()
    if not taxi and user.name:
        taxi = TaxiDriver.query.filter(TaxiDriver.name.ilike(user.name)).first()
    return taxi


LOCATION_ALIASES = {
    'jagwashar': 'jageshwar',
    'jageswar': 'jageshwar',
    'alomra': 'almora',
    'nanital': 'nainital',
    'dehli': 'delhi',
    'new delhi': 'delhi',
    'haldwani': 'kathgodam',
}

# Approximate hill-road distances (km, duration) between popular Uttarakhand/NCR hubs
ROUTE_DISTANCES = {
    frozenset(['jageshwar', 'almora']): (36, '1 hr 15 min'),
    frozenset(['jageshwar', 'nainital']): (98, '3 hr 15 min'),
    frozenset(['jageshwar', 'delhi']): (410, '9 hr 30 min'),
    frozenset(['jageshwar', 'kathgodam']): (122, '4 hr'),
    frozenset(['jageshwar', 'kasar devi']): (42, '1 hr 30 min'),
    frozenset(['jageshwar', 'pithoragarh']): (88, '3 hr'),
    frozenset(['almora', 'nainital']): (64, '2 hr 15 min'),
    frozenset(['almora', 'delhi']): (375, '8 hr 45 min'),
    frozenset(['almora', 'kathgodam']): (88, '3 hr'),
    frozenset(['almora', 'kausani']): (52, '1 hr 45 min'),
    frozenset(['nainital', 'delhi']): (315, '7 hr 15 min'),
    frozenset(['nainital', 'kathgodam']): (35, '1 hr 15 min'),
    frozenset(['nainital', 'mukteshwar']): (46, '1 hr 45 min'),
    frozenset(['rishikesh', 'chopta']): (202, '6 hr 30 min'),
    frozenset(['rishikesh', 'delhi']): (245, '5 hr 30 min'),
    frozenset(['dehradun', 'delhi']): (255, '5 hr 30 min'),
}


def _norm_place(raw: str) -> str:
    val = (raw or '').strip().lower()
    return LOCATION_ALIASES.get(val, val)


def _estimate_route(pickup: str, drop: str) -> tuple[int | None, str | None]:
    p = _norm_place(pickup)
    d = _norm_place(drop)
    if not p or not d or p == d:
        return None, None
    key = frozenset([p, d])
    if key in ROUTE_DISTANCES:
        return ROUTE_DISTANCES[key]
    if 'delhi' in (p, d):
        return 360, '8 hr 30 min'
    return 75, '2 hr 30 min'


@bp.route('/')
def index():
    """Rapido / Uber-style Uttarakhand Taxi & Mountain Cab finder."""
    district = request.args.get('district', '').strip()
    vehicle_type = request.args.get('vehicle_type', '').strip()
    pickup = request.args.get('pickup', '').strip()
    drop = request.args.get('drop', '').strip()

    query = TaxiDriver.query.filter(TaxiDriver.status.in_(['live', 'approved']))
    if district:
        query = query.filter(TaxiDriver.district.ilike(f'%{district}%'))
    if vehicle_type:
        query = query.filter(TaxiDriver.vehicle_type.ilike(vehicle_type))

    all_live = query.order_by(TaxiDriver.verified.desc(), TaxiDriver.rating.desc(), TaxiDriver.id.desc()).all()

    p_norm = _norm_place(pickup)
    d_norm = _norm_place(drop)
    est_km, est_duration = _estimate_route(pickup, drop)

    taxi_cards = []
    for t in all_live:
        hay = f"{t.district or ''} {t.routes_covered or ''} {t.region or ''}".lower()
        has_pickup = bool(p_norm and p_norm in hay)
        has_drop = bool(d_norm and d_norm in hay)

        if p_norm and d_norm:
            if has_pickup and has_drop:
                match_badge = 'Direct Route Match'
                score = 3
            elif has_pickup or has_drop:
                match_badge = 'Pickup / Corridor Match'
                score = 2
            else:
                continue  # Hide unrelated cabs when user searches a specific route
        elif p_norm:
            if not has_pickup:
                continue
            match_badge = f'Serves {pickup.title()}'
            score = 2
        elif d_norm:
            if not has_drop:
                continue
            match_badge = f'Goes to {drop.title()}'
            score = 2
        else:
            match_badge = 'Verified Hill Cab'
            score = 1

        route_fare = max(500, est_km * (t.rate_per_km or 18)) if est_km else None
        routes_list = [r.strip() for r in (t.routes_covered or '').split(',') if r.strip()]
        features_list = [f.strip() for f in (t.features or 'AC, Roof Carrier, Hill Assist').split(',') if f.strip()]

        taxi_cards.append({
            'taxi': t,
            'score': score,
            'match_badge': match_badge,
            'est_km': est_km,
            'est_duration': est_duration,
            'route_fare': route_fare,
            'routes_list': routes_list,
            'features_list': features_list,
        })

    # Fallback: if strict route filter matched 0, show all available regional cabs with a notice
    fallback_mode = False
    if (p_norm or d_norm) and not taxi_cards:
        fallback_mode = True
        for t in all_live:
            routes_list = [r.strip() for r in (t.routes_covered or '').split(',') if r.strip()]
            features_list = [f.strip() for f in (t.features or 'AC, Roof Carrier, Hill Assist').split(',') if f.strip()]
            taxi_cards.append({
                'taxi': t,
                'score': 0,
                'match_badge': 'Regional Hill Cab (Custom Route)',
                'est_km': est_km,
                'est_duration': est_duration,
                'route_fare': max(500, est_km * (t.rate_per_km or 18)) if est_km else None,
                'routes_list': routes_list,
                'features_list': features_list,
            })

    taxi_cards.sort(key=lambda c: (c['score'], c['taxi'].rating or 4.8), reverse=True)
    districts = sorted({t.district for t in TaxiDriver.query.filter(TaxiDriver.status.in_(['live', 'approved'])).all() if t.district})

    return render_template(
        'taxis/index.html',
        taxi_cards=taxi_cards,
        districts=districts,
        active_district=district,
        active_vehicle_type=vehicle_type,
        pickup=pickup,
        drop=drop,
        est_km=est_km,
        est_duration=est_duration,
        fallback_mode=fallback_mode,
        title='Book Mountain Taxis & Local Cabs — Beyond Tour'
    )


@bp.route('/<int:taxi_id>')
def detail(taxi_id):
    """Dedicated Taxi Driver profile page with availability calendar, routes, and booking."""
    taxi = TaxiDriver.query.get_or_404(taxi_id)
    if taxi.status not in ('live', 'approved'):
        if not current_user.is_authenticated or (taxi.user_id != current_user.id and current_user.role not in ('admin', 'tourism_board')):
            abort(404)

    booked_dates = set()
    confirmed = Booking.query.filter_by(target_type='taxi', target_id=taxi.id, status='confirmed').all()
    for cb in confirmed:
        if cb.check_in:
            end_d = cb.check_out if (cb.check_out and cb.check_out >= cb.check_in) else cb.check_in
            cur_d = cb.check_in
            while cur_d <= end_d:
                booked_dates.add(cur_d.isoformat())
                cur_d += timedelta(days=1)

    reviews = Review.query.filter_by(target_type='taxi', target_id=taxi.id).order_by(Review.created_at.desc()).all()
    routes_list = [r.strip() for r in (taxi.routes_covered or '').split(',') if r.strip()]

    return render_template(
        'taxis/detail.html',
        taxi=taxi,
        routes_list=routes_list,
        booked_dates=sorted(booked_dates),
        reviews=reviews,
        title=f'{taxi.name} — Verified Mountain Taxi | Beyond Tour'
    )


@bp.route('/<int:taxi_id>/book', methods=['POST'])
@login_required
def book_taxi(taxi_id):
    """Traveler submits a taxi booking request with advance payment (min ₹500, max 50%)."""
    taxi = TaxiDriver.query.get_or_404(taxi_id)
    if taxi.status not in ('live', 'approved'):
        flash('This taxi driver is not currently verified for public bookings.', 'warning')
        return redirect(url_for('taxis.index'))
    start_date_str = (request.form.get('start_date') or '').strip()
    end_date_str = (request.form.get('end_date') or '').strip()
    guests = request.form.get('guests', 2, type=int)
    pickup_drop = (request.form.get('pickup_drop') or '').strip()
    notes = (request.form.get('message') or '').strip()

    if not start_date_str:
        flash('Please select a pickup date.', 'warning')
        return redirect(url_for('taxis.index'))

    try:
        check_in = datetime.strptime(start_date_str, '%Y-%m-%d').date()
    except ValueError:
        flash('Invalid pickup date.', 'danger')
        return redirect(url_for('taxis.index'))

    if check_in < date.today():
        flash('Cannot book past dates. Please choose today or a future date.', 'warning')
        return redirect(url_for('taxis.detail', taxi_id=taxi.id))

    check_out = check_in
    if end_date_str:
        try:
            parsed_out = datetime.strptime(end_date_str, '%Y-%m-%d').date()
            if parsed_out >= check_in:
                check_out = parsed_out
        except ValueError:
            pass

    num_days = max(1, (check_out - check_in).days + 1)
    total_amount = num_days * (taxi.rate_per_day or 2800)
    requested_advance = request.form.get('advance_amount', type=int)
    payment = compute_payment_breakdown(total_amount, requested_advance)

    if not payment['is_valid_advance']:
        flash(
            f"Advance payment must be between ₹{payment['min_advance']:,} and ₹{payment['max_advance']:,} (50% of total).",
            'warning'
        )
        return redirect(url_for('taxis.index'))

    from app.idempotency import check_idempotency, extract_idempotency_key, save_idempotency
    idem_key = extract_idempotency_key()
    idem_hash = None
    if idem_key:
        idem_payload = {
            'taxi_id': taxi.id,
            'check_in': check_in.isoformat(),
            'check_out': check_out.isoformat(),
            'guests': guests,
            'advance': payment['advance_amount'],
        }
        state, info = check_idempotency(current_user.id, 'booking:taxi', idem_key, idem_payload)
        if state == 'conflict':
            return jsonify({'error': 'Idempotency-Key reused with different booking details'}), 409
        if state == 'replay':
            if request.is_json:
                return jsonify(info['body']), info['status']
            flash('Booking already submitted (duplicate request ignored).', 'info')
            return redirect(url_for('taxis.index'))
        idem_hash = info

    msg_parts = []
    if pickup_drop:
        msg_parts.append(f"Route / Pickup-Drop: {pickup_drop}")
    if notes:
        msg_parts.append(f"Notes: {notes}")

    booking = Booking(
        user_id=current_user.id,
        target_type='taxi',
        target_id=taxi.id,
        check_in=check_in,
        check_out=check_out,
        guests=guests,
        total_amount=total_amount,
        advance_amount=payment['advance_amount'],
        commission_amount=payment['commission_amount'],
        net_payout=payment['net_payout'],
        status='pending',
        message='\n'.join(msg_parts) or 'Mountain taxi booking request'
    )
    db.session.add(booking)
    db.session.flush()

    inbox_msg = TaxiMessage(
        taxi_id=taxi.id,
        traveler_id=current_user.id,
        sender_id=current_user.id,
        sender_role='traveler',
        message=(
            f"🚕 New Ride Request (#{booking.id})\n"
            f"Dates: {check_in.strftime('%b %d, %Y')} – {check_out.strftime('%b %d, %Y')} ({num_days} day{'s' if num_days != 1 else ''})\n"
            f"Passengers: {guests}\n"
            f"Total: ₹{total_amount:,} · Advance: ₹{payment['advance_amount']:,}\n"
            f"BeyondTour Fee (10%): ₹{payment['commission_amount']:,} · Net: ₹{payment['net_payout']:,}\n\n"
            f"{booking.message}"
        ),
        is_read=False
    )
    db.session.add(inbox_msg)
    db.session.commit()

    if idem_key and idem_hash:
        save_idempotency(
            current_user.id,
            'booking:taxi',
            idem_key,
            idem_hash,
            200,
            {'booking_id': booking.id, 'total_amount': total_amount},
        )

    flash(
        f"Taxi request #{booking.id} sent to {taxi.name}! Advance: ₹{payment['advance_amount']:,} (10% BeyondTour fee: ₹{payment['commission_amount']:,}).",
        'success'
    )
    return redirect(url_for('taxis.index'))


@bp.route('/dashboard', methods=['GET', 'POST'])
@login_required
def driver_dashboard():
    """Business-only workspace for Taxi Drivers."""
    if current_user.role not in ('taxi_driver', 'admin'):
        flash('Taxi Driver account required.', 'warning')
        return redirect(url_for('main.index'))

    taxi = _get_taxi_for_user(current_user)
    if not taxi:
        taxi = TaxiDriver(
            user_id=current_user.id,
            name=current_user.name,
            vehicle_type='SUV',
            vehicle_model='Mahindra Bolero / Innova',
            seating_capacity=6,
            region='kumaon',
            district=current_user.home_city or 'Nainital',
            routes_covered=f"{current_user.home_city or 'Nainital'} Local & Hill Transfers",
            rate_per_day=2800,
            rate_per_km=18,
            phone=current_user.phone_number or '',
            bio=current_user.bio or 'Verified local mountain taxi driver on Beyond Tour.',
            status='live',
            is_available=True,
        )
        db.session.add(taxi)
        db.session.commit()

    if request.method == 'POST':
        taxi.vehicle_type = (request.form.get('vehicle_type') or taxi.vehicle_type).strip()
        taxi.vehicle_model = (request.form.get('vehicle_model') or taxi.vehicle_model).strip()
        taxi.vehicle_number = (request.form.get('vehicle_number') or '').strip()
        taxi.seating_capacity = request.form.get('seating_capacity', type=int) or taxi.seating_capacity
        taxi.district = (request.form.get('district') or taxi.district).strip()
        taxi.routes_covered = (request.form.get('routes_covered') or '').strip()
        taxi.rate_per_day = request.form.get('rate_per_day', type=int) or taxi.rate_per_day
        taxi.rate_per_km = request.form.get('rate_per_km', type=int) or taxi.rate_per_km
        taxi.phone = (request.form.get('phone') or '').strip()
        taxi.bio = (request.form.get('bio') or '').strip()
        if request.form.get('vehicle_image'):
            taxi.vehicle_image = request.form.get('vehicle_image').strip()
        if request.form.get('profile_image'):
            taxi.profile_image = request.form.get('profile_image').strip()
        taxi.is_available = request.form.get('is_available') == 'on'
        db.session.commit()
        flash('Taxi profile and availability updated.', 'success')
        return redirect(url_for('taxis.driver_dashboard'))

    bookings = (
        Booking.query.options(joinedload(Booking.user))
        .filter_by(target_type='taxi', target_id=taxi.id)
        .order_by(Booking.created_at.desc())
        .all()
    )
    confirmed = [b for b in bookings if b.status == 'confirmed']
    total_payout = sum((b.net_payout or 0) for b in confirmed)

    booked_calendar = {}
    for cb in confirmed:
        if cb.check_in:
            end_d = cb.check_out if (cb.check_out and cb.check_out >= cb.check_in) else cb.check_in
            cur_d = cb.check_in
            traveler_name = cb.user.name if cb.user else f"Traveler #{cb.user_id}"
            while cur_d <= end_d:
                iso = cur_d.isoformat()
                booked_calendar.setdefault(iso, []).append({
                    'booking_id': cb.id,
                    'traveler': traveler_name,
                    'guests': cb.guests or 1,
                })
                cur_d += timedelta(days=1)

    from app.models import CommunityPost, CultureEntry
    my_posts = CommunityPost.query.filter_by(user_id=current_user.id).order_by(CommunityPost.created_at.desc()).all()
    my_events = CultureEntry.query.filter_by(guide_name=current_user.name).order_by(CultureEntry.created_at.desc()).all()

    return render_template(
        'taxis/dashboard.html',
        taxi=taxi,
        bookings=bookings,
        total_payout=total_payout,
        booked_calendar_json=json.dumps(booked_calendar),
        my_posts=my_posts,
        my_events=my_events,
        title='Taxi Driver Hub — Beyond Tour'
    )


@bp.route('/booking/<int:booking_id>/respond', methods=['POST'])
@login_required
def respond_booking(booking_id):
    """Taxi driver accepts or declines a taxi booking request."""
    booking = Booking.query.get_or_404(booking_id)
    if booking.target_type != 'taxi':
        flash('Invalid booking.', 'danger')
        return redirect(url_for('taxis.driver_dashboard'))

    taxi = _get_taxi_for_user(current_user)
    if not taxi or (booking.target_id != taxi.id and current_user.role != 'admin'):
        flash('Unauthorized.', 'danger')
        return redirect(url_for('taxis.driver_dashboard'))

    action = (request.form.get('action') or '').strip().lower()
    if action == 'accept':
        booking.status = 'confirmed'
        flash(f'Ride #{booking.id} accepted and added to your calendar.', 'success')
    elif action == 'decline':
        booking.status = 'declined'
        flash(f'Ride #{booking.id} declined.', 'info')
    db.session.commit()
    return redirect(url_for('taxis.driver_dashboard'))


@bp.route('/<int:taxi_id>/message', methods=['GET', 'POST'])
@login_required
def message_taxi(taxi_id):
    """In-site messaging page where travelers message a taxi driver directly on Beyond Tour."""
    taxi = TaxiDriver.query.get_or_404(taxi_id)

    if request.method == 'POST':
        msg_text = (request.form.get('message') or '').strip()
        if not msg_text:
            flash('Please enter a message before sending.', 'warning')
            return redirect(url_for('taxis.message_taxi', taxi_id=taxi.id))

        db.session.add(TaxiMessage(
            taxi_id=taxi.id,
            traveler_id=current_user.id,
            sender_id=current_user.id,
            sender_role='traveler',
            message=msg_text,
            is_read=False
        ))
        db.session.commit()
        flash(f'Message sent to {taxi.name} on Beyond Tour.', 'success')
        return redirect(url_for('taxis.message_taxi', taxi_id=taxi.id))

    unread = TaxiMessage.query.filter_by(
        taxi_id=taxi.id, traveler_id=current_user.id, sender_role='driver', is_read=False
    ).all()
    if unread:
        for m in unread:
            m.is_read = True
        db.session.commit()

    messages = TaxiMessage.query.filter_by(
        taxi_id=taxi.id, traveler_id=current_user.id
    ).order_by(TaxiMessage.created_at.asc()).all()

    return render_template(
        'taxis/message.html',
        taxi=taxi,
        messages=messages,
        title=f'Message {taxi.name} — Beyond Tour'
    )


@bp.route('/inbox', methods=['GET', 'POST'])
@login_required
def taxi_inbox():
    """In-site messaging inbox for Taxi Drivers and Travelers."""
    taxi_profile = _get_taxi_for_user(current_user)
    is_driver_mode = (current_user.role == 'taxi_driver') or (taxi_profile is not None)

    if is_driver_mode and taxi_profile:
        if request.method == 'POST':
            traveler_id = request.form.get('traveler_id', type=int)
            reply_text = (request.form.get('message') or '').strip()
            if not traveler_id or not reply_text:
                flash('Please select a traveler and enter your reply.', 'warning')
                return redirect(url_for('taxis.taxi_inbox', traveler_id=traveler_id))

            db.session.add(TaxiMessage(
                taxi_id=taxi_profile.id,
                traveler_id=traveler_id,
                sender_id=current_user.id,
                sender_role='driver',
                message=reply_text,
                is_read=False
            ))
            db.session.commit()
            flash('Reply sent to traveler.', 'success')
            return redirect(url_for('taxis.taxi_inbox', traveler_id=traveler_id))

        active_traveler_id = request.args.get('traveler_id', type=int)

        if active_traveler_id:
            TaxiMessage.query.filter_by(
                taxi_id=taxi_profile.id, traveler_id=active_traveler_id, sender_role='traveler', is_read=False
            ).update({'is_read': True})
            db.session.commit()

        all_msgs = (
            TaxiMessage.query.options(joinedload(TaxiMessage.traveler))
            .filter_by(taxi_id=taxi_profile.id)
            .order_by(TaxiMessage.created_at.desc())
            .all()
        )
        threads_map = {}
        for m in all_msgs:
            if m.traveler_id not in threads_map:
                threads_map[m.traveler_id] = {'traveler': m.traveler, 'last_message': m, 'unread_count': 0}
            if m.sender_role == 'traveler' and not m.is_read:
                threads_map[m.traveler_id]['unread_count'] += 1

        threads = list(threads_map.values())
        if not active_traveler_id and threads:
            active_traveler_id = threads[0]['traveler'].id
            updated = TaxiMessage.query.filter_by(
                taxi_id=taxi_profile.id, traveler_id=active_traveler_id, sender_role='traveler', is_read=False
            ).update({'is_read': True})
            if updated:
                db.session.commit()
                all_msgs = (
                    TaxiMessage.query.options(joinedload(TaxiMessage.traveler))
                    .filter_by(taxi_id=taxi_profile.id)
                    .order_by(TaxiMessage.created_at.desc())
                    .all()
                )
                threads_map = {}
                for m in all_msgs:
                    if m.traveler_id not in threads_map:
                        threads_map[m.traveler_id] = {'traveler': m.traveler, 'last_message': m, 'unread_count': 0}
                    if m.sender_role == 'traveler' and not m.is_read:
                        threads_map[m.traveler_id]['unread_count'] += 1
                threads = list(threads_map.values())

        active_traveler = db.session.get(User, active_traveler_id) if active_traveler_id else None
        active_messages = []
        next_msg_cursor = None
        if active_traveler:
            msg_cursor = request.args.get('msg_cursor', type=int)
            msg_limit = request.args.get('msg_limit', type=int) or 30
            if msg_cursor is not None or request.args.get('format') == 'json':
                msg_q = TaxiMessage.query.filter_by(
                    taxi_id=taxi_profile.id, traveler_id=active_traveler.id
                )
                active_messages, next_msg_cursor = cursor_paginate_desc(
                    msg_q, TaxiMessage.id, cursor=msg_cursor, limit=msg_limit
                )
                if request.args.get('format') == 'json':
                    return jsonify({
                        'items': [
                            {'id': m.id, 'sender_role': m.sender_role, 'message': m.message}
                            for m in active_messages
                        ],
                        'next_cursor': next_msg_cursor,
                    }), 200
            else:
                active_messages = [m for m in reversed(all_msgs) if m.traveler_id == active_traveler.id]

        return render_template(
            'taxis/inbox.html',
            is_driver_mode=True,
            taxi=taxi_profile,
            threads=threads,
            active_traveler=active_traveler,
            active_messages=active_messages,
            title='Taxi Driver Messages Inbox — Beyond Tour'
        )

    my_msgs = (
        TaxiMessage.query.options(joinedload(TaxiMessage.taxi))
        .filter_by(traveler_id=current_user.id)
        .order_by(TaxiMessage.created_at.desc())
        .all()
    )
    driver_threads_map = {}
    for m in my_msgs:
        if m.taxi_id not in driver_threads_map:
            driver_threads_map[m.taxi_id] = {'taxi': m.taxi, 'last_message': m, 'unread_count': 0}
        if m.sender_role == 'driver' and not m.is_read:
            driver_threads_map[m.taxi_id]['unread_count'] += 1

    return render_template(
        'taxis/inbox.html',
        is_driver_mode=False,
        driver_threads=list(driver_threads_map.values()),
        title='My Taxi Conversations — Beyond Tour'
    )


@bp.route('/upload-photo', methods=['POST'])
@login_required
def upload_taxi_photo():
    """Drag-and-drop / file upload for taxi driver or vehicle photo."""
    if current_user.role not in ('taxi_driver', 'admin'):
        return jsonify({'success': False, 'error': 'Unauthorized'}), 403
    taxi = _get_taxi_for_user(current_user)
    if not taxi:
        return jsonify({'success': False, 'error': 'Taxi profile not found'}), 404

    kind = (request.form.get('kind') or 'vehicle').strip()
    f = request.files.get('file')
    if not f or not f.filename:
        return jsonify({'success': False, 'error': 'No file provided'}), 400

    orig = secure_filename(f.filename)
    ext = orig.rsplit('.', 1)[-1].lower() if '.' in orig else ''
    if ext not in ('jpg', 'jpeg', 'png', 'webp'):
        return jsonify({'success': False, 'error': 'Only JPG, PNG, WEBP allowed'}), 400

    upload_dir = os.path.join(current_app.root_path, 'static', 'uploads', 'taxis')
    os.makedirs(upload_dir, exist_ok=True)
    fn = f"taxi_{taxi.id}_{kind}_{int(datetime.utcnow().timestamp())}.{ext}"
    f.save(os.path.join(upload_dir, fn))
    url = f"/static/uploads/taxis/{fn}"

    if kind == 'driver':
        taxi.profile_image = url
    else:
        taxi.vehicle_image = url
    db.session.commit()
    return jsonify({'success': True, 'url': url, 'kind': kind})
