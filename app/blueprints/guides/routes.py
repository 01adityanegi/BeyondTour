import json
from datetime import datetime, date, timedelta
from flask import render_template, request, redirect, url_for, flash, jsonify
from flask_login import login_required, current_user
from sqlalchemy.orm import joinedload
from app.blueprints.guides import bp
from app.extensions import db
from app.models import Guide, Booking, Review, CultureEntry, GuideMessage, User
from app.payment_utils import compute_payment_breakdown
from app.pagination import clamp_pagination, cursor_paginate_desc

from app.district_cards import get_guide_location_cards, get_district_search_terms

@bp.route('/')
def index():
    region = request.args.get('region', '').strip()
    district = request.args.get('district', '').strip()

    all_guides = Guide.query.filter(Guide.status.in_(['live', 'approved'])).all()
    location_cards = get_guide_location_cards(all_guides)

    query = Guide.query.filter(Guide.status.in_(['live', 'approved']))
    if region:
        query = query.filter_by(region=region)
    if district:
        terms = get_district_search_terms(district)
        conditions = []
        for term in terms:
            conditions.append(Guide.district.ilike(f'%{term}%'))
            conditions.append(Guide.districts_served.ilike(f'%{term}%'))
            conditions.append(Guide.bio.ilike(f'%{term}%'))
            conditions.append(Guide.name.ilike(f'%{term}%'))
        query = query.filter(db.or_(*conditions))
    page, per_page = clamp_pagination(
        request.args.get('page', 1, type=int),
        request.args.get('per_page', type=int),
        default_per_page=24,
    )
    pagination = query.order_by(Guide.verified.desc(), Guide.rating.desc()).paginate(
        page=page, per_page=per_page, error_out=False
    )
    guides = pagination.items

    return render_template(
        'guides/index.html',
        guides=guides,
        pagination=pagination,
        active_region=region,
        active_district=district,
        location_cards=location_cards,
        title='Local Guides — Beyond Tour'
    )



@bp.route('/<int:guide_id>')
def detail(guide_id):
    guide = Guide.query.get_or_404(guide_id)
    if guide.status not in ('live', 'approved'):
        from flask import abort
        if not current_user.is_authenticated or (guide.user_id != current_user.id and current_user.role not in ('admin', 'tourism_board')):
            abort(404)
    
    # Parse JSON fields safely
    try:
        specialties = json.loads(guide.specialties) if guide.specialties else []
    except Exception:
        specialties = [s.strip() for s in guide.specialties.split(',')] if guide.specialties else []

    try:
        languages = json.loads(guide.languages) if guide.languages else []
    except Exception:
        languages = [l.strip() for l in guide.languages.split(',')] if guide.languages else []

    try:
        gallery_images = json.loads(guide.gallery_images) if guide.gallery_images else []
    except Exception:
        gallery_images = []

    try:
        booked_dates = set(json.loads(guide.availability_dates) if guide.availability_dates else [])
    except Exception:
        booked_dates = set()

    confirmed_guide_bookings = Booking.query.filter_by(
        target_type='guide',
        target_id=guide.id,
        status='confirmed'
    ).all()
    for cb in confirmed_guide_bookings:
        if cb.check_in:
            end_d = cb.check_out if (cb.check_out and cb.check_out >= cb.check_in) else cb.check_in
            cur_d = cb.check_in
            while cur_d <= end_d:
                booked_dates.add(cur_d.isoformat())
                cur_d += timedelta(days=1)

    booked_dates = sorted(booked_dates)

    # Get reviews for this guide
    reviews = Review.query.filter_by(target_type='guide', target_id=guide.id).order_by(Review.created_at.desc()).all()

    # Check if current user has an existing booking with this guide
    confirmed_booking = False
    if current_user.is_authenticated:
        confirmed_booking = Booking.query.filter_by(
            user_id=current_user.id, target_type='guide', target_id=guide.id
        ).first() is not None

    # Festivals & Events curated by this guide
    curated_festivals = CultureEntry.query.filter(
        db.or_(CultureEntry.guide_id == guide.id, CultureEntry.guide_name == guide.name),
        CultureEntry.entry_type == 'festival'
    ).order_by(CultureEntry.created_at.desc()).all()

    return render_template(
        'guides/detail.html',
        guide=guide,
        specialties=specialties,
        languages=languages,
        gallery_images=gallery_images,
        booked_dates=booked_dates,
        reviews=reviews,
        curated_festivals=curated_festivals,
        confirmed_booking=confirmed_booking,
        title=f'{guide.name} — Verified Mountain Guide | Beyond Tour'
    )


@bp.route('/<int:guide_id>/book', methods=['POST'])
@login_required
def book_guide(guide_id):
    guide = Guide.query.get_or_404(guide_id)
    start_date_str = (request.form.get('start_date') or '').strip()
    end_date_str = (request.form.get('end_date') or '').strip()
    guests = request.form.get('guests', 1, type=int)
    message = (request.form.get('message') or '').strip()
    experiences = request.form.getlist('experiences')
    destinations = request.form.getlist('destinations')

    is_ajax = bool(
        request.headers.get('HX-Request') or
        request.headers.get('X-Requested-With') == 'XMLHttpRequest' or
        'application/json' in request.headers.get('Accept', '')
    )

    if not start_date_str:
        if is_ajax:
            return jsonify({'error': 'Please select a start date for your trek or tour.'}), 400
        flash('Please select a start date for your trek/tour.', 'warning')
        return redirect(url_for('guides.detail', guide_id=guide.id))

    check_in = None
    check_out = None
    for fmt in ('%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y', '%m/%d/%Y'):
        try:
            check_in = datetime.strptime(start_date_str, fmt).date()
            break
        except ValueError:
            pass

    if not check_in:
        if is_ajax:
            return jsonify({'error': 'Invalid start date format. Please select a valid date.'}), 400
        flash('Invalid start date format selected.', 'danger')
        return redirect(url_for('guides.detail', guide_id=guide.id))

    if check_in < date.today():
        if is_ajax:
            return jsonify({'error': 'Cannot book past dates. Please choose today or a future date.'}), 400
        flash('Cannot book past dates. Please choose today or a future date.', 'warning')
        return redirect(url_for('guides.detail', guide_id=guide.id))

    if end_date_str:
        for fmt in ('%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y', '%m/%d/%Y'):
            try:
                check_out = datetime.strptime(end_date_str, fmt).date()
                break
            except ValueError:
                pass

    if not check_out or check_out < check_in:
        check_out = check_in

    num_days = max(1, (check_out - check_in).days + 1)
    total_amount = num_days * (guide.daily_rate or 2400)
    requested_advance = request.form.get('advance_amount', type=int)
    payment = compute_payment_breakdown(total_amount, requested_advance)

    if not payment['is_valid_advance']:
        err_msg = f"Advance payment must be between ₹{payment['min_advance']:,} and ₹{payment['max_advance']:,} (50% of total)."
        if is_ajax:
            return jsonify({'error': err_msg}), 400
        flash(err_msg, 'warning')
        return redirect(url_for('guides.detail', guide_id=guide.id))

    # Build structured requirements from checklist
    sections = []
    if experiences:
        sections.append("Desired Experiences:\n" + "\n".join(f"• {e}" for e in experiences))
    if destinations:
        sections.append("Target Destinations:\n" + "\n".join(f"• {d}" for d in destinations))
    if message:
        sections.append("Traveler Notes & Pace:\n" + message)

    full_message = "\n\n".join(sections) if sections else (message or "Mountain trek / tour inquiry")

    booking = Booking(
        user_id=current_user.id,
        target_type='guide',
        target_id=guide.id,
        check_in=check_in,
        check_out=check_out,
        guests=guests,
        total_amount=total_amount,
        advance_amount=payment['advance_amount'],
        commission_amount=payment['commission_amount'],
        net_payout=payment['net_payout'],
        status='pending',
        message=full_message
    )
    db.session.add(booking)
    db.session.flush()

    inbox_msg = GuideMessage(
        guide_id=guide.id,
        traveler_id=current_user.id,
        sender_id=current_user.id,
        sender_role='traveler',
        message=_build_booking_inbox_message(booking, num_days, full_message),
        is_read=False
    )
    db.session.add(inbox_msg)
    db.session.commit()

    if is_ajax:
        return jsonify({
            'status': 'success',
            'guide_name': guide.name,
            'booking_id': booking.id,
            'check_in': check_in.strftime('%b %d, %Y'),
            'check_out': check_out.strftime('%b %d, %Y'),
            'num_days': num_days,
            'total_amount': total_amount,
            'advance_amount': payment['advance_amount'],
            'remaining_amount': payment['remaining_amount'],
            'commission_amount': payment['commission_amount'],
            'net_payout': payment['net_payout'],
            'experiences': experiences,
            'destinations': destinations,
            'message': f"Your request has been forwarded directly to {guide.name}. Reference ID: #{booking.id}."
        })

    flash(f'Booking request sent to {guide.name}! Reference ID: #{booking.id}.', 'success')
    return redirect(url_for('guides.detail', guide_id=guide.id))


def _build_booking_inbox_message(booking, num_days: int, details: str) -> str:
    """Format a guide booking request as a readable inbox message."""
    date_range = (
        f"{booking.check_in.strftime('%b %d, %Y')} – {booking.check_out.strftime('%b %d, %Y')}"
        if booking.check_out and booking.check_out != booking.check_in
        else booking.check_in.strftime('%b %d, %Y')
    )
    days_label = f"{num_days} day{'s' if num_days != 1 else ''}"
    guests_label = f"{booking.guests} traveler{'s' if booking.guests != 1 else ''}"
    total = booking.total_amount or 0
    total_str = f"₹{total:,}" if total else "TBD"
    adv = booking.advance_amount or 0
    comm = booking.commission_amount if booking.commission_amount is not None else int(round(total * 0.10))
    net = booking.net_payout if booking.net_payout is not None else max(0, total - comm)

    header = (
        f"📅 New Booking Request (#{booking.id})\n"
        f"Dates: {date_range} ({days_label})\n"
        f"Group Size: {guests_label}\n"
        f"Estimated Total: {total_str}\n"
        f"Advance Paid: ₹{adv:,} · Balance Due: ₹{max(0, total - adv):,}\n"
        f"BeyondTour Commission (10%): ₹{comm:,} · Your Net Payout: ₹{net:,}"
    )
    return f"{header}\n\n{details}" if details else header


def _get_guide_for_user(user):
    """Resolve the Guide profile linked to a logged-in user."""
    guide = Guide.query.filter_by(user_id=user.id).first()
    if not guide and user.name:
        guide = Guide.query.filter(Guide.name.ilike(user.name)).first()
    return guide


@bp.route('/<int:guide_id>/message', methods=['GET', 'POST'])
@login_required
def message_guide(guide_id):
    """In-site messaging page where travelers message a guide directly on Beyond Tour."""
    guide = Guide.query.get_or_404(guide_id)

    if request.method == 'POST':
        msg_text = (request.form.get('message') or '').strip()
        if not msg_text:
            flash('Please enter a message before sending.', 'warning')
            return redirect(url_for('guides.message_guide', guide_id=guide.id))

        new_msg = GuideMessage(
            guide_id=guide.id,
            traveler_id=current_user.id,
            sender_id=current_user.id,
            sender_role='traveler',
            message=msg_text,
            is_read=False
        )
        db.session.add(new_msg)
        db.session.commit()
        flash(f'Message sent to {guide.name} on Beyond Tour.', 'success')
        return redirect(url_for('guides.message_guide', guide_id=guide.id))

    # Mark guide replies as read when traveler opens conversation
    unread_replies = GuideMessage.query.filter_by(
        guide_id=guide.id,
        traveler_id=current_user.id,
        sender_role='guide',
        is_read=False
    ).all()
    if unread_replies:
        for m in unread_replies:
            m.is_read = True
        db.session.commit()

    messages = GuideMessage.query.filter_by(
        guide_id=guide.id,
        traveler_id=current_user.id
    ).order_by(GuideMessage.created_at.asc()).all()

    return render_template(
        'guides/message.html',
        guide=guide,
        messages=messages,
        title=f'Message {guide.name} — Beyond Tour'
    )


@bp.route('/inbox', methods=['GET', 'POST'])
@login_required
def guide_inbox():
    """In-site messaging inbox: Guides reply to travelers; Travelers view their guide chats."""
    guide_profile = _get_guide_for_user(current_user)
    is_guide_mode = (current_user.role == 'guide') or (guide_profile is not None)

    if is_guide_mode:
        if not guide_profile:
            # Auto-provision a basic Guide profile if user has role='guide'
            guide_profile = Guide(
                user_id=current_user.id,
                name=current_user.name,
                region='kumaon',
                district=current_user.home_city or 'Nainital',
                daily_rate=2200,
                languages=json.dumps(['Hindi', 'English']),
                specialties=json.dumps(['Cultural Walks', 'Himalayan Treks']),
                bio=current_user.bio or 'Local guide on Beyond Tour.',
                profile_image='/static/images/guides/default_guide.jpg',
                status='live'
            )
            db.session.add(guide_profile)
            db.session.commit()

        if request.method == 'POST':
            traveler_id = request.form.get('traveler_id', type=int)
            reply_text = (request.form.get('message') or '').strip()
            if not traveler_id or not reply_text:
                flash('Please select a traveler and enter your reply.', 'warning')
                return redirect(url_for('guides.guide_inbox', traveler_id=traveler_id))

            reply_msg = GuideMessage(
                guide_id=guide_profile.id,
                traveler_id=traveler_id,
                sender_id=current_user.id,
                sender_role='guide',
                message=reply_text,
                is_read=False
            )
            db.session.add(reply_msg)
            db.session.commit()
            flash('Reply sent to traveler on Beyond Tour.', 'success')
            return redirect(url_for('guides.guide_inbox', traveler_id=traveler_id))

        active_traveler_id = request.args.get('traveler_id', type=int)
        if active_traveler_id:
            updated = GuideMessage.query.filter_by(
                guide_id=guide_profile.id,
                traveler_id=active_traveler_id,
                sender_role='traveler',
                is_read=False,
            ).update({'is_read': True})
            if updated:
                db.session.commit()

        all_msgs = (
            GuideMessage.query.options(joinedload(GuideMessage.traveler))
            .filter_by(guide_id=guide_profile.id)
            .order_by(GuideMessage.created_at.desc())
            .all()
        )
        threads_map = {}
        for m in all_msgs:
            if m.traveler_id not in threads_map:
                threads_map[m.traveler_id] = {
                    'traveler': m.traveler,
                    'last_message': m,
                    'unread_count': 0
                }
            if m.sender_role == 'traveler' and not m.is_read:
                threads_map[m.traveler_id]['unread_count'] += 1

        threads = list(threads_map.values())
        if not active_traveler_id and threads:
            active_traveler_id = threads[0]['traveler'].id
            updated = GuideMessage.query.filter_by(
                guide_id=guide_profile.id,
                traveler_id=active_traveler_id,
                sender_role='traveler',
                is_read=False,
            ).update({'is_read': True})
            if updated:
                db.session.commit()
                all_msgs = (
                    GuideMessage.query.options(joinedload(GuideMessage.traveler))
                    .filter_by(guide_id=guide_profile.id)
                    .order_by(GuideMessage.created_at.desc())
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
        active_bookings = []
        next_msg_cursor = None
        if active_traveler:
            msg_cursor = request.args.get('msg_cursor', type=int)
            msg_limit = request.args.get('msg_limit', type=int) or 30
            if msg_cursor is not None or request.args.get('format') == 'json':
                msg_q = GuideMessage.query.filter_by(
                    guide_id=guide_profile.id, traveler_id=active_traveler.id
                )
                active_messages, next_msg_cursor = cursor_paginate_desc(
                    msg_q, GuideMessage.id, cursor=msg_cursor, limit=msg_limit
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
            active_bookings = Booking.query.filter_by(
                target_type='guide',
                target_id=guide_profile.id,
                user_id=active_traveler.id
            ).order_by(Booking.created_at.desc()).all()

        confirmed_bookings = (
            Booking.query.options(joinedload(Booking.user))
            .filter_by(
                target_type='guide',
                target_id=guide_profile.id,
                status='confirmed'
            )
            .order_by(Booking.check_in.asc())
            .all()
        )

        booked_calendar = {}
        for cb in confirmed_bookings:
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
                        'total': cb.total_amount or 0,
                        'advance': cb.advance_amount or 0,
                    })
                    cur_d += timedelta(days=1)

        return render_template(
            'guides/inbox.html',
            is_guide_mode=True,
            guide=guide_profile,
            threads=threads,
            active_traveler=active_traveler,
            active_messages=active_messages,
            active_bookings=active_bookings,
            confirmed_bookings=confirmed_bookings,
            booked_calendar_json=json.dumps(booked_calendar),
            title='Guide Messages Inbox — Beyond Tour'
        )

    # Traveler mode: show all guides this traveler has messaged
    my_msgs = (
        GuideMessage.query.options(joinedload(GuideMessage.guide))
        .filter_by(traveler_id=current_user.id)
        .order_by(GuideMessage.created_at.desc())
        .all()
    )
    guide_threads_map = {}
    for m in my_msgs:
        if m.guide_id not in guide_threads_map:
            guide_threads_map[m.guide_id] = {
                'guide': m.guide,
                'last_message': m,
                'unread_count': 0
            }
        if m.sender_role == 'guide' and not m.is_read:
            guide_threads_map[m.guide_id]['unread_count'] += 1

    return render_template(
        'guides/inbox.html',
        is_guide_mode=False,
        guide_threads=list(guide_threads_map.values()),
        title='My Guide Messages — Beyond Tour'
    )


@bp.route('/booking/<int:booking_id>/respond', methods=['POST'])
@login_required
def respond_booking(booking_id):
    """Allow a guide to accept or decline a pending booking inquiry."""
    booking = Booking.query.get_or_404(booking_id)
    if booking.target_type != 'guide':
        flash('Invalid booking type.', 'danger')
        return redirect(url_for('guides.guide_inbox'))

    guide_profile = _get_guide_for_user(current_user)
    if not guide_profile or (booking.target_id != guide_profile.id and current_user.role != 'admin'):
        flash('You are not authorized to respond to this booking.', 'danger')
        return redirect(url_for('guides.guide_inbox'))

    action = (request.form.get('action') or '').strip().lower()
    if action not in ('accept', 'decline'):
        flash('Invalid action.', 'warning')
        return redirect(url_for('guides.guide_inbox', traveler_id=booking.user_id))

    if action == 'accept':
        booking.status = 'confirmed'
        date_range = (
            f"{booking.check_in.strftime('%b %d, %Y')} – {booking.check_out.strftime('%b %d, %Y')}"
            if booking.check_out and booking.check_out != booking.check_in
            else booking.check_in.strftime('%b %d, %Y')
        )
        auto_text = (
            f"✅ Booking #{booking.id} Accepted!\n"
            f"Your trip dates ({date_range}) are now confirmed and added to {guide_profile.name}'s booked calendar."
        )
        flash(f'Booking #{booking.id} accepted and added to your booked calendar.', 'success')
    else:
        booking.status = 'declined'
        auto_text = (
            f"❌ Booking #{booking.id} Declined.\n"
            f"{guide_profile.name} is unavailable for the requested dates. Please feel free to message for alternate dates."
        )
        flash(f'Booking #{booking.id} declined.', 'info')

    reply_msg = GuideMessage(
        guide_id=guide_profile.id,
        traveler_id=booking.user_id,
        sender_id=current_user.id,
        sender_role='guide',
        message=auto_text,
        is_read=False
    )
    db.session.add(reply_msg)
    db.session.commit()
    return redirect(url_for('guides.guide_inbox', traveler_id=booking.user_id))
