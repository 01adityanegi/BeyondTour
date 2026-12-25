from flask import render_template, current_app, make_response, jsonify, request
from flask_login import login_required
from sqlalchemy import text
from app.blueprints.main import bp
from app.extensions import csrf, db, limiter
from app.models import BackgroundJob, Destination, CultureEntry, FoodItem, Hotel


@bp.route('/')
def index():
    featured_destinations = Destination.query.filter_by(featured=True).limit(6).all()
    recent_festivals = CultureEntry.query.filter_by(entry_type='festival').limit(4).all()
    featured_foods = FoodItem.query.limit(6).all()
    featured_hotels = Hotel.query.filter(
        Hotel.featured.is_(True),
        Hotel.status.in_(['live', 'approved'])
    ).limit(3).all()
    return render_template(
        'main/index.html',
        destinations=featured_destinations,
        festivals=recent_festivals,
        foods=featured_foods,
        hotels=featured_hotels,
        title='Beyond Tour — Go Beyond the Guidebook'
    )


@bp.route('/about')
def about():
    return render_template('main/about.html', title='About — Beyond Tour')


@bp.route('/offline')
def offline():
    return render_template('offline.html', title='Offline Mode — Beyond Tour')


@bp.route('/trip-planner')
@bp.route('/trip-planner/')
@bp.route('/trip_planner')
@bp.route('/trip_planner/')
@bp.route('/trip_planner/<path:subpath>')
@bp.route('/trip-planner/<path:subpath>')
def trip_planner_alias(subpath=None):
    from flask import redirect, url_for, request
    qs = f"?{request.query_string.decode('utf-8')}" if request.query_string else ""
    if subpath:
        return redirect(f"/plan/{subpath}{qs}")
    return redirect(f"/plan/{qs}")


@bp.route('/sw.js')
def service_worker():
    response = make_response(current_app.send_static_file('sw.js'))
    response.headers['Content-Type'] = 'application/javascript'
    response.headers['Service-Worker-Allowed'] = '/'
    return response


@bp.route('/favicon.ico')
def favicon():
    return current_app.send_static_file('favicon.ico')


@bp.route('/health/live')
@limiter.exempt
def health_live():
    """Liveness probe: confirms the Flask process is up without touching external services."""
    return jsonify({'status': 'ok'}), 200


@bp.route('/health/ready')
@limiter.exempt
def health_ready():
    """Readiness probe: checks database and Redis connectivity without exposing secrets."""
    checks = {'database': 'error', 'redis': 'skipped'}
    ready = True

    try:
        db.session.execute(text('SELECT 1'))
        checks['database'] = 'ok'
    except Exception:
        checks['database'] = 'error'
        ready = False

    redis_url = (current_app.config.get('REDIS_URL') or '').strip()
    if not redis_url:
        rl_uri = (current_app.config.get('RATELIMIT_STORAGE_URI') or '').strip()
        if rl_uri.startswith(('redis://', 'rediss://')):
            redis_url = rl_uri

    if redis_url:
        try:
            import redis as redis_lib
            client = redis_lib.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2)
            client.ping()
            checks['redis'] = 'ok'
        except Exception:
            checks['redis'] = 'error'
            ready = False
    elif current_app.config.get('HEALTH_REQUIRE_REDIS'):
        checks['redis'] = 'missing'
        ready = False

    status_code = 200 if ready else 503
    return jsonify({'status': 'ok' if ready else 'degraded', 'checks': checks}), status_code


@bp.route('/jobs/<int:job_id>/status', methods=['GET'])
@login_required
def job_status(job_id):
    job = db.session.get(BackgroundJob, job_id)
    if not job:
        return jsonify({'error': 'Job not found'}), 404
    return jsonify({
        'id': job.id,
        'job_type': job.job_type,
        'priority': job.priority,
        'status': job.status,
        'attempts': job.attempts,
        'max_attempts': job.max_attempts,
        'last_error': job.last_error,
    }), 200


@bp.route('/jobs/callback', methods=['POST'])
@csrf.exempt
@limiter.limit("60 per minute")
def job_callback():
    from app.job_queue import process_job_execution
    from app.webhooks import verify_webhook_signature

    secret = current_app.config.get('WEBHOOK_SIGNING_SECRET', '')
    raw_body = request.get_data()
    ok, err = verify_webhook_signature(
        raw_body,
        request.headers.get('X-Signature'),
        request.headers.get('X-Timestamp'),
        secret,
    )
    if not ok:
        return jsonify({'error': err or 'Unauthorized'}), 401

    import json as _json
    try:
        data = _json.loads(raw_body.decode('utf-8')) if raw_body else {}
    except ValueError:
        data = {}
    job_id = data.get('job_id')
    if not job_id:
        return jsonify({'error': 'Missing job_id'}), 400
    job = process_job_execution(int(job_id), lambda payload: {'acknowledged': True, **payload})
    return jsonify({'id': job.id, 'status': job.status}), 200
