import json
import os
import re
import secrets
from datetime import datetime, timedelta
from flask import render_template, request, redirect, url_for, flash, abort, jsonify, send_from_directory
from flask_login import current_user
from app.extensions import db, limiter
from app.blueprints.admin import bp
from app.doc_security import get_private_doc_dir, generate_signed_doc_token, verify_signed_doc_token
from app.services.doc_ai_verifier import apply_ai_check_to_doc, verify_document_with_ai
from app.models import (
    User, Destination, CultureEntry, FoodItem, Hotel, Guide, TaxiDriver, LocalBusiness,
    VerificationDocument, Notification, CommunityPost, Comment, AuditLog, SiteContent,
    Booking, Review, Wishlist
)
from app.forms import (
    AdminDestinationForm, AdminCultureForm, AdminFoodForm, SiteContentForm
)


KUMAON_DISTRICTS = {'almora', 'nainital', 'pithoragarh', 'bageshwar', 'champawat', 'udham singh nagar'}


def slugify(text):
    text = re.sub(r'[^\w\s-]', '', text.lower()).strip()
    return re.sub(r'[-\s]+', '-', text)


def log_audit(action, target_type, target_id, details=None, reason=None):
    """Append-only immutable audit log entry with admin ID, reason, and IP address."""
    try:
        log = AuditLog(
            user_id=current_user.id if current_user.is_authenticated else None,
            action=action,
            target_type=target_type,
            target_id=target_id,
            reason=reason,
            details=details,
            ip_address=request.remote_addr if request else None,
        )
        db.session.add(log)
        db.session.commit()
    except Exception:
        db.session.rollback()


def _pending_counts():
    h_pend = Hotel.query.filter(Hotel.status.in_(['pending', 'changes_requested'])).count()
    g_pend = Guide.query.filter(Guide.status.in_(['pending', 'changes_requested'])).count()
    t_pend = TaxiDriver.query.filter(TaxiDriver.status == 'pending').count()
    b_pend = LocalBusiness.query.filter(LocalBusiness.status == 'pending').count()
    return {
        'hotels': h_pend,
        'guides': g_pend,
        'taxis': t_pend,
        'businesses': b_pend,
        'total': h_pend + g_pend + t_pend + b_pend,
    }


@bp.context_processor
def inject_admin_globals():
    try:
        counts = _pending_counts()
        flagged = CommunityPost.query.filter_by(is_flagged=True).count()
    except Exception:
        counts = {'hotels': 0, 'guides': 0, 'taxis': 0, 'businesses': 0, 'total': 0}
        flagged = 0
    return {
        'admin_pending': counts,
        'admin_flagged_count': flagged,
    }


# ---------------------------------------------------------------------------
# 1. Overview & Live Analytics
# ---------------------------------------------------------------------------
@bp.route('/')
def index():
    now = datetime.utcnow()
    total_users = User.query.count()
    active_today = User.query.filter(User.last_active_at >= now - timedelta(days=1)).count()
    active_7d = User.query.filter(User.last_active_at >= now - timedelta(days=7)).count()
    active_30d = User.query.filter(User.last_active_at >= now - timedelta(days=30)).count()

    homestays_approved = Hotel.query.filter(Hotel.status.in_(['live', 'approved'])).count()
    homestays_pending = Hotel.query.filter_by(status='pending').count()

    taxis_approved = TaxiDriver.query.filter(TaxiDriver.status.in_(['live', 'approved'])).count()
    taxis_pending = TaxiDriver.query.filter_by(status='pending').count()

    guides_approved = Guide.query.filter(Guide.status.in_(['live', 'approved'])).count()
    guides_pending = Guide.query.filter_by(status='pending').count()

    businesses_approved = LocalBusiness.query.filter(LocalBusiness.status.in_(['live', 'approved'])).count()
    businesses_pending = LocalBusiness.query.filter_by(status='pending').count()

    flagged_posts_count = CommunityPost.query.filter_by(is_flagged=True).count()

    # 7-day user activity chart data
    days_labels = []
    signups_series = []
    docs_series = []
    for offset in range(6, -1, -1):
        day_start = (now - timedelta(days=offset)).replace(hour=0, minute=0, second=0, microsecond=0)
        day_end = day_start + timedelta(days=1)
        days_labels.append(day_start.strftime('%d %b'))
        signups_series.append(User.query.filter(User.created_at >= day_start, User.created_at < day_end).count())
        docs_series.append(VerificationDocument.query.filter(VerificationDocument.created_at >= day_start, VerificationDocument.created_at < day_end).count())

    activity_chart = {
        'labels': days_labels,
        'signups': signups_series,
        'documents': docs_series,
    }
    category_chart = {
        'labels': ['Homestays', 'Taxis', 'Guides', 'Local Businesses'],
        'approved': [homestays_approved, taxis_approved, guides_approved, businesses_approved],
        'pending': [homestays_pending, taxis_pending, guides_pending, businesses_pending],
    }

    recent_logs = AuditLog.query.order_by(AuditLog.created_at.desc()).limit(10).all()
    recent_users = User.query.order_by(User.created_at.desc()).limit(5).all()
    recent_docs = VerificationDocument.query.order_by(VerificationDocument.created_at.desc()).limit(5).all()
    flagged_posts = CommunityPost.query.filter_by(is_flagged=True).order_by(CommunityPost.created_at.desc()).limit(5).all()

    return render_template(
        'admin/index.html',
        total_users=total_users,
        active_today=active_today,
        active_7d=active_7d,
        active_30d=active_30d,
        homestays_approved=homestays_approved,
        homestays_pending=homestays_pending,
        taxis_approved=taxis_approved,
        taxis_pending=taxis_pending,
        guides_approved=guides_approved,
        guides_pending=guides_pending,
        businesses_approved=businesses_approved,
        businesses_pending=businesses_pending,
        flagged_posts_count=flagged_posts_count,
        activity_chart_json=json.dumps(activity_chart),
        category_chart_json=json.dumps(category_chart),
        recent_logs=recent_logs,
        recent_users=recent_users,
        recent_docs=recent_docs,
        flagged_posts=flagged_posts,
        title='Admin Overview & Analytics — Beyond Tour'
    )


# ---------------------------------------------------------------------------
# Destinations Management
# ---------------------------------------------------------------------------
@bp.route('/destinations')
def destinations():
    q = request.args.get('q', '').strip()
    query = Destination.query
    if q:
        query = query.filter(
            db.or_(
                Destination.name.ilike(f'%{q}%'),
                Destination.district.ilike(f'%{q}%'),
                Destination.region.ilike(f'%{q}%')
            )
        )
    items = query.order_by(Destination.name.asc()).all()
    return render_template('admin/destinations.html', destinations=items, query=q, title='Destinations — Admin')


@bp.route('/destinations/new', methods=['GET', 'POST'])
def destination_new():
    form = AdminDestinationForm()
    if form.validate_on_submit():
        slug = form.slug.data.strip() if form.slug.data else slugify(form.name.data)
        existing = Destination.query.filter_by(slug=slug).first()
        if existing:
            slug = f"{slug}-{int(datetime.utcnow().timestamp())}"

        dest = Destination(
            name=form.name.data.strip(),
            slug=slug,
            region=form.region.data,
            district=form.district.data,
            category=form.category.data,
            lat=form.lat.data,
            lng=form.lng.data,
            altitude_m=form.altitude_m.data,
            best_time=form.best_time.data,
            description=form.description.data,
            cover_image_url=form.cover_image_url.data,
            featured=form.featured.data
        )
        db.session.add(dest)
        db.session.commit()
        log_audit('create', 'destination', dest.id, f"Created destination {dest.name}")
        flash(f"Destination '{dest.name}' created successfully.", 'success')
        return redirect(url_for('admin.destinations'))

    return render_template('admin/destination_form.html', form=form, destination=None, title='New Destination — Admin')


@bp.route('/destinations/<int:dest_id>/edit', methods=['GET', 'POST'])
def destination_edit(dest_id):
    dest = Destination.query.get_or_404(dest_id)
    form = AdminDestinationForm(obj=dest)
    if form.validate_on_submit():
        form.populate_obj(dest)
        db.session.commit()
        log_audit('update', 'destination', dest.id, f"Updated destination {dest.name}")
        flash(f"Destination '{dest.name}' updated successfully.", 'success')
        return redirect(url_for('admin.destinations'))

    return render_template('admin/destination_form.html', form=form, destination=dest, title=f'Edit {dest.name} — Admin')


@bp.route('/destinations/<int:dest_id>/delete', methods=['POST'])
def destination_delete(dest_id):
    dest = Destination.query.get_or_404(dest_id)
    name = dest.name
    db.session.delete(dest)
    db.session.commit()
    log_audit('delete', 'destination', dest_id, f"Deleted destination {name}")
    flash(f"Destination '{name}' deleted.", 'info')
    return redirect(url_for('admin.destinations'))


# ---------------------------------------------------------------------------
# Culture & Festivals Management
# ---------------------------------------------------------------------------
@bp.route('/culture')
def culture():
    q = request.args.get('q', '').strip()
    entry_type = request.args.get('type', 'all').strip()
    query = CultureEntry.query
    if q:
        query = query.filter(
            db.or_(
                CultureEntry.title.ilike(f'%{q}%'),
                CultureEntry.district.ilike(f'%{q}%'),
                CultureEntry.venue.ilike(f'%{q}%')
            )
        )
    if entry_type != 'all':
        query = query.filter_by(entry_type=entry_type)

    items = query.order_by(CultureEntry.month_number.asc(), CultureEntry.title.asc()).all()
    return render_template('admin/culture.html', culture_entries=items, query=q, entry_type=entry_type, title='Culture & Festivals — Admin')


@bp.route('/culture/new', methods=['GET', 'POST'])
def culture_new():
    form = AdminCultureForm()
    if form.validate_on_submit():
        slug = form.slug.data.strip() if form.slug.data else slugify(form.title.data)
        # Auto-derive region based on district
        district_val = (form.district.data or '').lower().strip()
        region_derived = 'kumaon' if district_val in KUMAON_DISTRICTS else 'garhwal'

        month_map = {
            'January': 1, 'February': 2, 'March': 3, 'April': 4,
            'May': 5, 'June': 6, 'July': 7, 'August': 8,
            'September': 9, 'October': 10, 'November': 11, 'December': 12
        }
        month_num = month_map.get(form.month_name.data, 1)

        entry = CultureEntry(
            title=form.title.data.strip(),
            slug=slug,
            subtitle=form.subtitle.data,
            entry_type=form.entry_type.data,
            category=form.category.data,
            region=region_derived,
            district=form.district.data,
            venue=form.venue.data,
            deity_or_ritual=form.deity_or_ritual.data,
            when_celebrated=form.when_celebrated.data,
            month_name=form.month_name.data or None,
            month_number=month_num,
            attendance=form.attendance.data,
            story_text=form.story_text.data,
            travel_tips=form.travel_tips.data,
            cover_image_url=form.cover_image_url.data,
            is_happening_soon=form.is_happening_soon.data,
            unesco=form.unesco.data,
            gi_tag=form.gi_tag.data
        )
        db.session.add(entry)
        db.session.commit()
        log_audit('create', 'culture', entry.id, f"Created culture entry {entry.title} ({region_derived})")
        flash(f"Culture entry '{entry.title}' created successfully.", 'success')
        return redirect(url_for('admin.culture'))

    return render_template('admin/culture_form.html', form=form, entry=None, title='New Culture Entry — Admin')


@bp.route('/culture/<int:entry_id>/edit', methods=['GET', 'POST'])
def culture_edit(entry_id):
    entry = CultureEntry.query.get_or_404(entry_id)
    form = AdminCultureForm(obj=entry)
    if form.validate_on_submit():
        form.populate_obj(entry)
        district_val = (entry.district or '').lower().strip()
        entry.region = 'kumaon' if district_val in KUMAON_DISTRICTS else 'garhwal'
        month_map = {
            'January': 1, 'February': 2, 'March': 3, 'April': 4,
            'May': 5, 'June': 6, 'July': 7, 'August': 8,
            'September': 9, 'October': 10, 'November': 11, 'December': 12
        }
        if form.month_name.data:
            entry.month_number = month_map.get(form.month_name.data, entry.month_number)
        db.session.commit()
        log_audit('update', 'culture', entry.id, f"Updated culture entry {entry.title}")
        flash(f"Culture entry '{entry.title}' updated successfully.", 'success')
        return redirect(url_for('admin.culture'))

    return render_template('admin/culture_form.html', form=form, entry=entry, title=f'Edit {entry.title} — Admin')


@bp.route('/culture/<int:entry_id>/delete', methods=['POST'])
def culture_delete(entry_id):
    entry = CultureEntry.query.get_or_404(entry_id)
    title = entry.title
    db.session.delete(entry)
    db.session.commit()
    log_audit('delete', 'culture', entry_id, f"Deleted culture entry {title}")
    flash(f"Culture entry '{title}' deleted.", 'info')
    return redirect(url_for('admin.culture'))


# ---------------------------------------------------------------------------
# Local Food Management
# ---------------------------------------------------------------------------
@bp.route('/food')
def food():
    region = request.args.get('region', 'all').strip().lower()
    query = FoodItem.query
    if region in ('kumaon', 'garhwal'):
        query = query.filter_by(region=region)
    foods = query.order_by(FoodItem.name.asc()).all()
    return render_template('admin/food.html', foods=foods, region=region, title='Local Food Items — Admin')


@bp.route('/food/new', methods=['GET', 'POST'])
def food_new():
    form = AdminFoodForm()
    if form.validate_on_submit():
        item = FoodItem(
            name=form.name.data.strip(),
            region=form.region.data,
            category=form.category.data,
            description=form.description.data,
            ingredients=form.ingredients.data,
            where_to_try=form.where_to_try.data,
            image_url=form.image_url.data
        )
        db.session.add(item)
        db.session.commit()
        log_audit('create', 'food', item.id, f"Created food item {item.name}")
        flash(f"Food item '{item.name}' created successfully.", 'success')
        return redirect(url_for('admin.food'))

    return render_template('admin/food_form.html', form=form, food=None, title='New Food Item — Admin')


@bp.route('/food/<int:food_id>/edit', methods=['GET', 'POST'])
def food_edit(food_id):
    item = FoodItem.query.get_or_404(food_id)
    form = AdminFoodForm(obj=item)
    if form.validate_on_submit():
        form.populate_obj(item)
        db.session.commit()
        log_audit('update', 'food', item.id, f"Updated food item {item.name}")
        flash(f"Food item '{item.name}' updated successfully.", 'success')
        return redirect(url_for('admin.food'))

    return render_template('admin/food_form.html', form=form, food=item, title=f'Edit {item.name} — Admin')


@bp.route('/food/<int:food_id>/delete', methods=['POST'])
def food_delete(food_id):
    item = FoodItem.query.get_or_404(food_id)
    name = item.name
    db.session.delete(item)
    db.session.commit()
    log_audit('delete', 'food', food_id, f"Deleted food item {name}")
    flash(f"Food item '{name}' deleted.", 'info')
    return redirect(url_for('admin.food'))


# ---------------------------------------------------------------------------
# Hotels & Homestays Approval Queue
# ---------------------------------------------------------------------------
@bp.route('/hotels')
def hotels():
    status_filter = request.args.get('status', 'all').strip()
    query = Hotel.query
    if status_filter != 'all':
        query = query.filter_by(status=status_filter)
    hotel_list = query.order_by(Hotel.created_at.desc()).all()
    return render_template(
        'admin/hotels.html',
        hotels=hotel_list,
        status_filter=status_filter,
        title='Hotels & Homestays Approval — Admin'
    )


@bp.route('/hotels/<int:hotel_id>/approve', methods=['POST'])
def hotel_approve(hotel_id):
    hotel = Hotel.query.get_or_404(hotel_id)
    hotel.status = 'live'
    hotel.admin_note = None
    db.session.commit()
    log_audit('approve', 'hotel', hotel.id, f"Approved hotel {hotel.name} to live status")
    if request.headers.get('HX-Request'):
        return render_template('admin/_hotel_status_cell.html', hotel=hotel)
    flash(f"Hotel '{hotel.name}' has been approved and is now live.", 'success')
    return redirect(request.referrer or url_for('admin.hotels'))


@bp.route('/hotels/<int:hotel_id>/request-changes', methods=['POST'])
def hotel_request_changes(hotel_id):
    hotel = Hotel.query.get_or_404(hotel_id)
    note = request.form.get('admin_note', '').strip()
    hotel.status = 'changes_requested'
    hotel.admin_note = note if note else 'Please verify your pricing and license information.'
    db.session.commit()
    log_audit('request_changes', 'hotel', hotel.id, f"Requested changes on hotel {hotel.name}: {hotel.admin_note}")
    if request.headers.get('HX-Request'):
        return render_template('admin/_hotel_status_cell.html', hotel=hotel)
    flash(f"Changes requested for '{hotel.name}'. Vendor has been notified.", 'warning')
    return redirect(request.referrer or url_for('admin.hotels'))


@bp.route('/hotels/<int:hotel_id>/delete', methods=['POST'])
def hotel_delete(hotel_id):
    hotel = Hotel.query.get_or_404(hotel_id)
    name = hotel.name

    # Clean up associated reviews, wishlists, and bookings
    Review.query.filter_by(target_type='hotel', target_id=hotel_id).delete()
    Wishlist.query.filter_by(target_type='hotel', target_id=hotel_id).delete()
    Booking.query.filter_by(target_type='hotel', target_id=hotel_id).delete()

    db.session.delete(hotel)
    db.session.commit()

    log_audit('delete', 'hotel', hotel_id, f"Permanently deleted stay '{name}' from platform")

    if request.headers.get('HX-Request'):
        return '', 200

    flash(f"Stay '{name}' has been permanently deleted from the site.", 'info')
    return redirect(request.referrer or url_for('admin.hotels'))


# ---------------------------------------------------------------------------
# Guides Approval Queue
# ---------------------------------------------------------------------------
@bp.route('/guides')
def guides():
    status_filter = request.args.get('status', 'all').strip()
    query = Guide.query
    if status_filter != 'all':
        query = query.filter_by(status=status_filter)
    guide_list = query.order_by(Guide.id.desc()).all()
    return render_template(
        'admin/guides.html',
        guides=guide_list,
        status_filter=status_filter,
        title='Local Guides Approval — Admin'
    )


@bp.route('/guides/<int:guide_id>/approve', methods=['POST'])
def guide_approve(guide_id):
    guide = Guide.query.get_or_404(guide_id)
    guide.status = 'live'
    guide.admin_note = None
    db.session.commit()
    log_audit('approve', 'guide', guide.id, f"Approved guide {guide.name} to live status")
    if request.headers.get('HX-Request'):
        return render_template('admin/_guide_status_cell.html', guide=guide)
    flash(f"Guide '{guide.name}' has been approved.", 'success')
    return redirect(request.referrer or url_for('admin.guides'))


@bp.route('/guides/<int:guide_id>/request-changes', methods=['POST'])
def guide_request_changes(guide_id):
    guide = Guide.query.get_or_404(guide_id)
    note = request.form.get('admin_note', '').strip()
    guide.status = 'changes_requested'
    guide.admin_note = note if note else 'Please update your guide license and emergency certification.'
    db.session.commit()
    log_audit('request_changes', 'guide', guide.id, f"Requested changes for guide {guide.name}: {guide.admin_note}")
    if request.headers.get('HX-Request'):
        return render_template('admin/_guide_status_cell.html', guide=guide)
    flash(f"Changes requested for guide '{guide.name}'.", 'warning')
    return redirect(request.referrer or url_for('admin.guides'))


@bp.route('/guides/<int:guide_id>/toggle-verified', methods=['POST'])
def guide_toggle_verified(guide_id):
    guide = Guide.query.get_or_404(guide_id)
    guide.verified = not guide.verified
    db.session.commit()
    status_str = 'verified' if guide.verified else 'unverified'
    log_audit('update', 'guide', guide.id, f"Set guide {guide.name} as {status_str}")
    if request.headers.get('HX-Request'):
        return render_template('admin/_guide_status_cell.html', guide=guide)
    flash(f"Guide '{guide.name}' is now {status_str}.", 'info')
    return redirect(request.referrer or url_for('admin.guides'))


@bp.route('/guides/<int:guide_id>/delete', methods=['POST'])
def guide_delete(guide_id):
    guide = Guide.query.get_or_404(guide_id)
    name = guide.name

    # Unlink any culture entries created by this guide so cultural content remains intact
    CultureEntry.query.filter_by(guide_id=guide_id).update({
        'guide_id': None,
        'guide_name': f"{name} (Past Guide)"
    })

    # Clean up associated reviews, wishlists, and bookings
    Review.query.filter_by(target_type='guide', target_id=guide_id).delete()
    Wishlist.query.filter_by(target_type='guide', target_id=guide_id).delete()
    Booking.query.filter_by(target_type='guide', target_id=guide_id).delete()

    db.session.delete(guide)
    db.session.commit()

    log_audit('delete', 'guide', guide_id, f"Permanently deleted guide '{name}' from platform")

    if request.headers.get('HX-Request'):
        return '', 200

    flash(f"Guide '{name}' has been permanently deleted from the site.", 'info')
    return redirect(request.referrer or url_for('admin.guides'))


# ---------------------------------------------------------------------------
# Community Moderation Queue
# ---------------------------------------------------------------------------
@bp.route('/community')
def community():
    filter_mode = request.args.get('filter', 'all').strip()
    query = CommunityPost.query
    if filter_mode == 'flagged':
        query = query.filter_by(is_flagged=True)
    posts = query.order_by(CommunityPost.created_at.desc()).all()
    reviews = Review.query.order_by(Review.created_at.desc()).limit(25).all()
    return render_template(
        'admin/community.html',
        posts=posts,
        reviews=reviews,
        filter_mode=filter_mode,
        title='Content Moderation — Admin'
    )


@bp.route('/community/post/<int:post_id>/toggle-hidden', methods=['POST'])
def community_toggle_hidden(post_id):
    post = CommunityPost.query.get_or_404(post_id)
    post.is_hidden = not post.is_hidden
    db.session.commit()
    state = 'hidden' if post.is_hidden else 'restored'
    log_audit('hide' if post.is_hidden else 'restore', 'community_post', post.id, f"{state.capitalize()} post #{post.id}")
    if request.headers.get('HX-Request'):
        return render_template('admin/_community_post_row.html', post=post)
    flash(f"Post #{post.id} has been {state}.", 'info')
    return redirect(request.referrer or url_for('admin.community'))


@bp.route('/community/post/<int:post_id>/unflag', methods=['POST'])
def community_unflag(post_id):
    post = CommunityPost.query.get_or_404(post_id)
    post.is_flagged = False
    db.session.commit()
    log_audit('unflag', 'community_post', post.id, f"Dismissed flags on post #{post.id}")
    if request.headers.get('HX-Request'):
        return render_template('admin/_community_post_row.html', post=post)
    flash(f"Flags cleared for post #{post.id}.", 'success')
    return redirect(request.referrer or url_for('admin.community'))


# ---------------------------------------------------------------------------
# Festival Calendar Timeline
# ---------------------------------------------------------------------------
@bp.route('/calendar')
def calendar():
    entries = CultureEntry.query.filter_by(entry_type='festival').order_by(CultureEntry.month_number.asc()).all()
    months_data = {}
    month_names = [
        'January', 'February', 'March', 'April', 'May', 'June',
        'July', 'August', 'September', 'October', 'November', 'December'
    ]
    for idx, name in enumerate(month_names, start=1):
        months_data[name] = [e for e in entries if e.month_number == idx or e.month_name == name]

    return render_template(
        'admin/calendar.html',
        months_data=months_data,
        month_names=month_names,
        title='Himalayan Festival Calendar — Admin'
    )


# ---------------------------------------------------------------------------
# Site Content Editable Strings
# ---------------------------------------------------------------------------
DEFAULT_STRINGS = [
    ('announcement_banner', '', 'Optional site-wide announcement banner shown to users (leave blank to hide)'),
    ('maintenance_mode', 'off', 'Set to "on" to enable scheduled maintenance mode (admins still have access)'),
    ('platform_commission_rate', '10%', 'BeyondTour platform commission applied to bookings'),
    ('hero_tagline', 'Go Beyond the Guidebook: Authentic Uttarakhand', 'Hero banner headline on the homepage'),
    ('hero_subtitle', 'Curated Himalayan journeys across Kumaon & Garhwal — authentic cultural immersion, verified homestays, and sacred festivals.', 'Hero banner secondary description'),
    ('culture_badge', 'GI-Tagged Living Himalayan Crafts & Sacred Fairs', 'Pill badge over Culture index header'),
    ('vendor_commission_notice', 'Transparent 10% Platform Fee · Flexible Advance Payments', 'Platform commission and booking policy notice')
]


@bp.route('/site-content')
def site_content():
    # Seed default strings if empty
    for key, val, desc in DEFAULT_STRINGS:
        if not SiteContent.query.filter_by(key=key).first():
            db.session.add(SiteContent(key=key, value=val, description=desc))
    db.session.commit()

    items = SiteContent.query.order_by(SiteContent.key.asc()).all()
    form = SiteContentForm()
    return render_template('admin/site_content.html', items=items, form=form, title='Site Copy Strings — Admin')


@bp.route('/site-content/update', methods=['POST'])
def site_content_update():
    form = SiteContentForm()
    if form.validate_on_submit():
        item = SiteContent.query.filter_by(key=form.key.data).first()
        if not item:
            item = SiteContent(key=form.key.data)
            db.session.add(item)
        item.value = form.value.data
        if form.description.data:
            item.description = form.description.data
        db.session.commit()
        log_audit('update', 'site_content', item.id, f"Updated site copy for key '{item.key}'")
        flash(f"Copy string for '{item.key}' saved.", 'success')
    else:
        flash("Failed to update copy string. Please check required fields.", 'danger')
    return redirect(url_for('admin.site_content'))


@bp.route('/feature-flags', methods=['GET'])
def feature_flags_list():
    from app.feature_flags import get_all_flags
    return jsonify({'flags': get_all_flags()}), 200


@bp.route('/metrics', methods=['GET'])
def admin_metrics():
    from app.metrics import compute_slo_snapshot
    return jsonify(compute_slo_snapshot()), 200


@bp.route('/feature-flags/<flag_name>/toggle', methods=['POST'])
@limiter.limit("30 per minute")
def feature_flag_toggle(flag_name):
    from app.feature_flags import DEFAULT_FLAGS, is_enabled, set_flag
    if flag_name not in DEFAULT_FLAGS:
        return jsonify({'error': 'Unknown feature flag'}), 404
    data = request.get_json(silent=True) or {}
    if 'enabled' in data:
        new_state = bool(data['enabled'])
    else:
        new_state = not is_enabled(flag_name)
    set_flag(flag_name, new_state)
    log_audit('update', 'feature_flag', None, f"Set feature flag '{flag_name}' to {'on' if new_state else 'off'}")
    if request.is_json:
        return jsonify({'flag': flag_name, 'enabled': new_state}), 200
    flash(f"Feature flag '{flag_name}' is now {'enabled' if new_state else 'disabled'}.", 'success')
    return redirect(url_for('admin.site_content'))


# ---------------------------------------------------------------------------
# Audit Log History
# ---------------------------------------------------------------------------
@bp.route('/audit-log')
def audit_log():
    page = request.args.get('page', 1, type=int)
    logs = AuditLog.query.order_by(AuditLog.created_at.desc()).paginate(page=page, per_page=25)
    return render_template('admin/audit_log.html', logs=logs, title='Immutable Audit Logs — Admin')


# ---------------------------------------------------------------------------
# 2. Verification Queue & Private Document Viewer
# ---------------------------------------------------------------------------
PROVIDER_MODELS = {
    'guide': Guide,
    'taxi': TaxiDriver,
    'hotel': Hotel,
    'local_business': LocalBusiness,
}


def _provider_user_id(provider_type, obj):
    return obj.owner_id if provider_type == 'hotel' else obj.user_id


def _serialize_verification_item(provider_type, obj):
    uid = _provider_user_id(provider_type, obj)
    user = User.query.get(uid) if uid else None
    docs = VerificationDocument.query.filter_by(
        provider_type=provider_type, target_id=obj.id
    ).order_by(VerificationDocument.created_at.desc()).all()
    doc_payloads = []
    for d in docs:
        try:
            parsed_issues = json.loads(d.ai_issues) if d.ai_issues else []
        except (TypeError, ValueError):
            parsed_issues = []
        doc_payloads.append({
            'id': d.id,
            'doc_type': d.doc_type,
            'original_filename': d.original_filename,
            'mime_type': d.mime_type,
            'file_size': d.file_size,
            'status': d.status,
            'signed_url': url_for('admin.view_private_doc', token=generate_signed_doc_token(d.id)),
            'created_at': d.created_at.strftime('%d %b %Y, %I:%M %p') if d.created_at else '',
            'ai_status': d.ai_status or 'pending',
            'ai_confidence': d.ai_confidence,
            'ai_detected_type': d.ai_detected_type or '',
            'ai_summary': d.ai_summary or '',
            'ai_issues': parsed_issues if isinstance(parsed_issues, list) else [],
            'ai_checked_at': d.ai_checked_at.strftime('%d %b %Y, %I:%M %p') if d.ai_checked_at else '',
        })
    legacy_doc_url = getattr(obj, 'id_document_url', '') or ''
    if not doc_payloads and legacy_doc_url:
        is_pdf = legacy_doc_url.lower().endswith('.pdf')
        doc_payloads.append({
            'id': f'legacy-{provider_type}-{obj.id}',
            'doc_type': 'id_document',
            'original_filename': legacy_doc_url.split('/')[-1] or 'Uploaded Document',
            'mime_type': 'application/pdf' if is_pdf else 'image/jpeg',
            'file_size': 0,
            'status': getattr(obj, 'verification_status', 'pending') or 'pending',
            'signed_url': legacy_doc_url,
            'created_at': obj.created_at.strftime('%d %b %Y') if getattr(obj, 'created_at', None) else '',
        })
    preview_image = getattr(obj, 'cover_image_url', '') or getattr(obj, 'profile_image', '') or ''
    return {
        'provider_type': provider_type,
        'id': obj.id,
        'name': obj.name,
        'district': getattr(obj, 'district', '') or '',
        'status': obj.status or 'pending',
        'verification_status': getattr(obj, 'verification_status', 'pending') or 'pending',
        'rejection_reason': getattr(obj, 'rejection_reason', '') or '',
        'verified': bool(getattr(obj, 'verified', False)),
        'featured': bool(getattr(obj, 'featured', False)),
        'user_name': user.name if user else 'Unlinked',
        'user_email': user.email if user else '',
        'user_phone': user.phone_number if user and user.phone_number else '',
        'user_id': uid,
        'preview_image': preview_image,
        'created_at': obj.created_at.strftime('%d %b %Y') if getattr(obj, 'created_at', None) else '—',
        'docs': doc_payloads,
    }


@bp.route('/verification')
def verification():
    category = request.args.get('category', 'all').strip()
    status_filter = request.args.get('status', 'pending').strip()
    q = request.args.get('q', '').strip().lower()

    items = []
    types_to_query = [category] if category in PROVIDER_MODELS else list(PROVIDER_MODELS.keys())
    for ptype in types_to_query:
        model = PROVIDER_MODELS[ptype]
        for obj in model.query.order_by(model.id.desc()).all():
            item = _serialize_verification_item(ptype, obj)
            norm_status = 'approved' if item['status'] in ('live', 'approved') else item['status']
            if status_filter != 'all':
                if status_filter == 'pending' and norm_status not in ('pending', 'reupload_requested', 'changes_requested'):
                    continue
                elif status_filter != 'pending' and norm_status != status_filter and item['verification_status'] != status_filter:
                    continue
            if q:
                hay = f"{item['name']} {item['district']} {item['user_name']} {item['user_email']}".lower()
                if q not in hay:
                    continue
            items.append(item)

    return render_template(
        'admin/verification.html',
        items=items,
        category=category,
        status_filter=status_filter,
        query=q,
        title='Verification Queue — Admin'
    )


@bp.route('/verification/<provider_type>/<int:target_id>/action', methods=['POST'])
@limiter.limit("60 per minute")
def verification_action(provider_type, target_id):
    model = PROVIDER_MODELS.get(provider_type)
    if not model:
        abort(404)
    obj = model.query.get_or_404(target_id)
    action = (request.form.get('action') or '').strip().lower()
    reason = (request.form.get('reason') or '').strip()

    if action not in ('approve', 'reject', 'reupload'):
        flash('Invalid verification action.', 'danger')
        return redirect(url_for('admin.verification'))

    if action in ('reject', 'reupload') and not reason:
        flash('A reason is required when rejecting or requesting document re-upload.', 'warning')
        return redirect(request.referrer or url_for('admin.verification'))

    uid = _provider_user_id(provider_type, obj)
    docs = VerificationDocument.query.filter_by(provider_type=provider_type, target_id=obj.id).all()

    if action == 'approve':
        obj.status = 'live'
        if hasattr(obj, 'verification_status'):
            obj.verification_status = 'approved'
        if hasattr(obj, 'verified'):
            obj.verified = True
        if hasattr(obj, 'rejection_reason'):
            obj.rejection_reason = None
        for d in docs:
            d.status = 'approved'
            d.rejection_reason = None
            d.reviewed_by = current_user.id
            d.reviewed_at = datetime.utcnow()
        if uid:
            db.session.add(Notification(
                user_id=uid,
                title=f'{obj.name} Verified & Approved!',
                message='Your verification documents were approved by Beyond Tour Admin. Your listing is now live on the platform.',
                category='verification'
            ))
        log_audit('approve', provider_type, obj.id, f"Approved {provider_type} '{obj.name}'", reason='Verified by admin')
        flash(f"{obj.name} approved and published live!", 'success')

    elif action == 'reject':
        obj.status = 'rejected'
        if hasattr(obj, 'verification_status'):
            obj.verification_status = 'rejected'
        if hasattr(obj, 'verified'):
            obj.verified = False
        if hasattr(obj, 'rejection_reason'):
            obj.rejection_reason = reason
        for d in docs:
            d.status = 'rejected'
            d.rejection_reason = reason
            d.reviewed_by = current_user.id
            d.reviewed_at = datetime.utcnow()
        if uid:
            db.session.add(Notification(
                user_id=uid,
                title=f'Verification Rejected for {obj.name}',
                message=f'Reason: {reason}. Please update your details and resubmit.',
                category='verification'
            ))
        log_audit('reject', provider_type, obj.id, f"Rejected {provider_type} '{obj.name}'", reason=reason)
        flash(f"{obj.name} rejected with reason.", 'info')

    else:  # reupload
        obj.status = 'pending'
        if hasattr(obj, 'verification_status'):
            obj.verification_status = 'reupload_requested'
        if hasattr(obj, 'verified'):
            obj.verified = False
        if hasattr(obj, 'rejection_reason'):
            obj.rejection_reason = reason
        for d in docs:
            d.status = 'reupload_requested'
            d.rejection_reason = reason
            d.reviewed_by = current_user.id
            d.reviewed_at = datetime.utcnow()
        if uid:
            db.session.add(Notification(
                user_id=uid,
                title=f'Document Re-upload Requested for {obj.name}',
                message=f'Admin requested a clearer document: {reason}',
                category='verification'
            ))
        log_audit('request_reupload', provider_type, obj.id, f"Requested re-upload for {provider_type} '{obj.name}'", reason=reason)
        flash(f"Re-upload requested for {obj.name}.", 'warning')

    db.session.commit()
    return redirect(request.referrer or url_for('admin.verification'))


@bp.route('/documents/view/<token>')
def view_private_doc(token):
    """Serve private verification document exclusively to authenticated admins via short-lived signed URL."""
    doc_id = verify_signed_doc_token(token, max_age_seconds=300)
    if not doc_id:
        abort(403)
    doc = VerificationDocument.query.get_or_404(doc_id)
    file_path = os.path.join(get_private_doc_dir(), doc.stored_filename)
    if os.path.isfile(file_path):
        resp = send_from_directory(
            get_private_doc_dir(),
            doc.stored_filename,
            mimetype=doc.mime_type,
            as_attachment=False
        )
    elif doc.file_data:
        from flask import Response
        resp = Response(doc.file_data, mimetype=doc.mime_type)
    else:
        abort(404)
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    resp.headers['Cache-Control'] = 'no-store'
    return resp


@bp.route('/verification/doc/<int:doc_id>/ai-check', methods=['POST'])
@limiter.limit("30 per minute")
def ai_check_verification_doc(doc_id):
    """Run or re-run AI document verification on a private VerificationDocument."""
    doc = VerificationDocument.query.get_or_404(doc_id)
    file_bytes = doc.file_data
    if not file_bytes:
        file_path = os.path.join(get_private_doc_dir(), doc.stored_filename)
        if os.path.isfile(file_path):
            with open(file_path, 'rb') as f:
                file_bytes = f.read()

    if not file_bytes:
        if request.is_json or 'application/json' in (request.headers.get('Accept') or ''):
            return jsonify({'error': 'Document file bytes not found.'}), 404
        flash('Document file bytes not found.', 'danger')
        return redirect(request.referrer or url_for('admin.verification'))

    applicant = User.query.get(doc.user_id) if doc.user_id else None
    result = verify_document_with_ai(
        file_bytes=file_bytes,
        mime_type=doc.mime_type,
        provider_type=doc.provider_type,
        doc_type=doc.doc_type,
        applicant_name=applicant.name if applicant else '',
    )
    apply_ai_check_to_doc(doc, result)
    log_audit(
        'ai_doc_check',
        doc.provider_type,
        doc.target_id,
        f"AI checked doc #{doc.id} ({doc.doc_type}): {result['ai_status']} ({result['confidence']}%)",
        reason=result.get('summary'),
    )
    db.session.commit()

    payload = {
        'id': doc.id,
        'ai_status': doc.ai_status,
        'ai_confidence': doc.ai_confidence,
        'ai_detected_type': doc.ai_detected_type or '',
        'ai_summary': doc.ai_summary or '',
        'ai_issues': result.get('issues') or [],
        'ai_checked_at': doc.ai_checked_at.strftime('%d %b %Y, %I:%M %p') if doc.ai_checked_at else '',
    }
    if request.is_json or 'application/json' in (request.headers.get('Accept') or '') or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return jsonify(payload), 200

    flash(f"AI check complete: {payload['ai_status']} ({payload['ai_confidence']}%)", 'info')
    return redirect(request.referrer or url_for('admin.verification'))


# ---------------------------------------------------------------------------
# 3. Unified Listings Management (Homestays, Taxis, Guides, Local Businesses)
# ---------------------------------------------------------------------------
@bp.route('/listings')
def listings():
    category = request.args.get('category', 'all').strip()
    status_filter = request.args.get('status', 'all').strip()
    sort_by = request.args.get('sort', 'newest').strip()
    q = request.args.get('q', '').strip().lower()
    page = max(1, request.args.get('page', 1, type=int))
    per_page = 15

    rows = []
    types_to_query = [category] if category in PROVIDER_MODELS else list(PROVIDER_MODELS.keys())
    for ptype in types_to_query:
        model = PROVIDER_MODELS[ptype]
        for obj in model.query.all():
            item = _serialize_verification_item(ptype, obj)
            norm = 'approved' if item['status'] in ('live', 'approved') else item['status']
            item['norm_status'] = norm
            if status_filter != 'all' and norm != status_filter:
                continue
            if q:
                hay = f"{item['name']} {item['district']} {item['user_name']}".lower()
                if q not in hay:
                    continue
            rows.append(item)

    if sort_by == 'name':
        rows.sort(key=lambda r: (r['name'] or '').lower())
    else:
        rows.sort(key=lambda r: r['id'], reverse=True)

    total = len(rows)
    total_pages = max(1, (total + per_page - 1) // per_page)
    page = min(page, total_pages)
    paged_rows = rows[(page - 1) * per_page: page * per_page]

    return render_template(
        'admin/listings.html',
        rows=paged_rows,
        total=total,
        page=page,
        total_pages=total_pages,
        category=category,
        status_filter=status_filter,
        sort_by=sort_by,
        query=q,
        title='Listings Management — Admin'
    )


@bp.route('/listings/<provider_type>/<int:target_id>/toggle-featured', methods=['POST'])
@limiter.limit("60 per minute")
def listing_toggle_featured(provider_type, target_id):
    model = PROVIDER_MODELS.get(provider_type)
    if not model:
        abort(404)
    obj = model.query.get_or_404(target_id)
    obj.featured = not bool(getattr(obj, 'featured', False))
    db.session.commit()
    state = 'featured' if obj.featured else 'unfeatured'
    log_audit('update', provider_type, obj.id, f"Marked {provider_type} '{obj.name}' as {state}")
    flash(f"'{obj.name}' is now {state}.", 'success')
    return redirect(request.referrer or url_for('admin.listings'))


@bp.route('/listings/<provider_type>/<int:target_id>/status', methods=['POST'])
@limiter.limit("60 per minute")
def listing_set_status(provider_type, target_id):
    model = PROVIDER_MODELS.get(provider_type)
    if not model:
        abort(404)
    obj = model.query.get_or_404(target_id)
    new_status = (request.form.get('status') or '').strip().lower()
    if new_status not in ('live', 'pending', 'rejected', 'suspended'):
        flash('Invalid status.', 'danger')
        return redirect(request.referrer or url_for('admin.listings'))
    obj.status = new_status
    if new_status == 'live' and hasattr(obj, 'verified'):
        obj.verified = True
        if hasattr(obj, 'verification_status'):
            obj.verification_status = 'approved'
    elif new_status in ('rejected', 'suspended') and hasattr(obj, 'verified'):
        obj.verified = False
    db.session.commit()
    log_audit('update', provider_type, obj.id, f"Set {provider_type} '{obj.name}' status to {new_status}")
    flash(f"Updated '{obj.name}' status to {new_status}.", 'info')
    return redirect(request.referrer or url_for('admin.listings'))


# ---------------------------------------------------------------------------
# 4. Content Moderation (Reviews Delete)
# ---------------------------------------------------------------------------
@bp.route('/reviews/<int:review_id>/delete', methods=['POST'])
@limiter.limit("60 per minute")
def review_delete(review_id):
    rev = Review.query.get_or_404(review_id)
    db.session.delete(rev)
    db.session.commit()
    log_audit('delete', 'review', review_id, f"Deleted review #{review_id}")
    flash(f"Review #{review_id} deleted.", 'info')
    return redirect(request.referrer or url_for('admin.community'))


# ---------------------------------------------------------------------------
# 5. Users & Roles Management
# ---------------------------------------------------------------------------
@bp.route('/users')
def users():
    role_filter = request.args.get('role', 'all').strip()
    q = request.args.get('q', '').strip()
    page = max(1, request.args.get('page', 1, type=int))

    query = User.query
    if role_filter != 'all':
        query = query.filter_by(role=role_filter)
    if q:
        query = query.filter(db.or_(User.name.ilike(f'%{q}%'), User.email.ilike(f'%{q}%')))

    pagination = query.order_by(User.created_at.desc()).paginate(page=page, per_page=20)
    return render_template(
        'admin/users.html',
        pagination=pagination,
        users=pagination.items,
        role_filter=role_filter,
        query=q,
        title='Users & Roles — Admin'
    )


# ---------------------------------------------------------------------------
# 6. Dedicated Taxi Drivers Management Section
# ---------------------------------------------------------------------------
@bp.route('/drivers')
def drivers():
    status_filter = request.args.get('status', 'all').strip()
    q = request.args.get('q', '').strip()
    query = TaxiDriver.query
    if status_filter != 'all':
        if status_filter == 'approved':
            query = query.filter(TaxiDriver.status.in_(['live', 'approved']))
        else:
            query = query.filter_by(status=status_filter)
    if q:
        query = query.filter(db.or_(
            TaxiDriver.name.ilike(f'%{q}%'),
            TaxiDriver.district.ilike(f'%{q}%'),
            TaxiDriver.vehicle_model.ilike(f'%{q}%'),
            TaxiDriver.routes_covered.ilike(f'%{q}%'),
        ))
    driver_list = query.order_by(TaxiDriver.id.desc()).all()
    return render_template(
        'admin/drivers.html',
        drivers=driver_list,
        status_filter=status_filter,
        query=q,
        title='Taxi Drivers Management — Admin'
    )


@bp.route('/users/<int:user_id>/toggle-suspend', methods=['POST'])
@limiter.limit("60 per minute")
def user_toggle_suspend(user_id):
    user = User.query.get_or_404(user_id)
    if user.id == current_user.id:
        flash('You cannot suspend your own admin account.', 'warning')
        return redirect(url_for('admin.users'))

    reason = (request.form.get('reason') or '').strip()
    user.is_active_account = not user.is_active_account
    user.suspension_reason = reason if not user.is_active_account else None
    db.session.commit()
    action = 'restore_user' if user.is_active_account else 'suspend_user'
    log_audit(action, 'user', user.id, f"{action} for {user.email}", reason=reason or None)
    flash(f"User {user.email} is now {'active' if user.is_active_account else 'suspended'}.", 'info')
    return redirect(request.referrer or url_for('admin.users'))


@bp.route('/users/<int:user_id>/revoke-verification', methods=['POST'])
@limiter.limit("60 per minute")
def user_revoke_verification(user_id):
    user = User.query.get_or_404(user_id)
    reason = (request.form.get('reason') or 'Verification revoked by administrator').strip()
    for g in Guide.query.filter_by(user_id=user.id).all():
        g.verified = False
        g.status = 'pending'
        g.verification_status = 'rejected'
        g.rejection_reason = reason
    for t in TaxiDriver.query.filter_by(user_id=user.id).all():
        t.verified = False
        t.status = 'pending'
        t.verification_status = 'rejected'
        t.rejection_reason = reason
    for h in Hotel.query.filter_by(owner_id=user.id).all():
        h.status = 'pending'
        h.verification_status = 'rejected'
        h.rejection_reason = reason
    for b in LocalBusiness.query.filter_by(user_id=user.id).all():
        b.verified = False
        b.status = 'pending'
        b.verification_status = 'rejected'
        b.rejection_reason = reason

    db.session.add(Notification(
        user_id=user.id,
        title='Verification Revoked',
        message=f'Your provider verification was revoked: {reason}',
        category='verification'
    ))
    db.session.commit()
    log_audit('revoke_verification', 'user', user.id, f"Revoked verification for {user.email}", reason=reason)
    flash(f"Revoked verification for {user.name}.", 'warning')
    return redirect(request.referrer or url_for('admin.users'))


@bp.route('/users/<int:user_id>/toggle-2fa', methods=['POST'])
@limiter.limit("30 per minute")
def user_toggle_2fa(user_id):
    user = User.query.get_or_404(user_id)
    user.two_factor_enabled = not bool(user.two_factor_enabled)
    if user.two_factor_enabled and not user.totp_secret:
        user.totp_secret = secrets.token_hex(16)
    db.session.commit()
    log_audit('update', 'user', user.id, f"{'Enabled' if user.two_factor_enabled else 'Disabled'} 2FA hook for {user.email}")
    flash(f"2FA hook {'enabled' if user.two_factor_enabled else 'disabled'} for {user.email}.", 'success')
    return redirect(request.referrer or url_for('admin.users'))
