import json
from datetime import datetime, timedelta
from flask import render_template, request, redirect, url_for, flash, jsonify, abort
from flask_login import login_required, current_user
from app.blueprints.taxis import bp
from app.extensions import db
from app.models import TaxiDriver, Booking, Review
from app.payment_utils import compute_payment_breakdown


def _get_taxi_for_user(user):
    taxi = TaxiDriver.query.filter_by(user_id=user.id).first()
    if not taxi and user.name:
        taxi = TaxiDriver.query.filter(TaxiDriver.name.ilike(user.name)).first()
    return taxi


@bp.route('/')
def index():
    """Traveler-facing Uttarakhand Taxi & Mountain Cab directory."""
    district = request.args.get('district', '').strip()
    vehicle_type = request.args.get('vehicle_type', '').strip()

    query = TaxiDriver.query.filter(TaxiDriver.status.in_(['live', 'approved']))
    if district:
        query = query.filter(TaxiDriver.district.ilike(f'%{district}%'))
    if vehicle_type:
        query = query.filter(TaxiDriver.vehicle_type.ilike(vehicle_type))

    taxis = query.order_by(TaxiDriver.verified.desc(), TaxiDriver.id.desc()).all()
    districts = sorted({t.district for t in TaxiDriver.query.filter(TaxiDriver.status.in_(['live', 'approved'])).all() if t.district})
    return render_template(
        'taxis/index.html',
        taxis=taxis,
        districts=districts,
        active_district=district,
        active_vehicle_type=vehicle_type,
        title='Mountain Taxis & Local Drivers — Beyond Tour'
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
    db.session.commit()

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
        taxi.is_available = request.form.get('is_available') == 'on'
        db.session.commit()
        flash('Taxi profile and availability updated.', 'success')
        return redirect(url_for('taxis.driver_dashboard'))

    bookings = Booking.query.filter_by(target_type='taxi', target_id=taxi.id).order_by(Booking.created_at.desc()).all()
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

    return render_template(
        'taxis/dashboard.html',
        taxi=taxi,
        bookings=bookings,
        total_payout=total_payout,
        booked_calendar_json=json.dumps(booked_calendar),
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
