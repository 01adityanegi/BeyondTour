from flask import Flask
from werkzeug.middleware.proxy_fix import ProxyFix
from config import Config
from app.extensions import db, login_manager, migrate, csrf, limiter


def create_app(config_class=Config):
    app = Flask(__name__)
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_port=1)
    app.config.from_object(config_class)

    from app.logging_utils import configure_logging
    configure_logging(app)

    from app.tracing import init_tracing
    init_tracing(app)

    from app.asset_manifest import asset_url
    app.jinja_env.globals['asset_url'] = asset_url

    from app.observability import init_sentry
    init_sentry(app)

    from app.security_headers import register_security_headers
    register_security_headers(app)

    from app.feature_flags import is_enabled as feature_enabled
    app.jinja_env.globals['feature_enabled'] = feature_enabled

    # Initialize extensions
    db.init_app(app)
    login_manager.init_app(app)
    migrate.init_app(app, db)
    csrf.init_app(app)
    limiter.init_app(app)

    from app.rls import register_rls_hooks
    register_rls_hooks(db)

    login_manager.login_view = 'auth.login'
    login_manager.login_message_category = 'info'
    login_manager.login_message = 'Please log in to access this page.'

    # Custom Jinja2 filters
    import json as _json
    @app.template_filter('from_json')
    def from_json_filter(value):
        if not value:
            return []
        if isinstance(value, (list, dict)):
            return value
        if isinstance(value, str):
            val_strip = value.strip()
            if (val_strip.startswith('[') and val_strip.endswith(']')) or \
               (val_strip.startswith('{') and val_strip.endswith('}')):
                try:
                    return _json.loads(val_strip)
                except Exception:
                    pass
            # Comma-separated fallback
            if ',' in val_strip:
                return [x.strip() for x in val_strip.split(',') if x.strip()]
            return [val_strip] if val_strip else []
        return []

    @app.template_filter('clean_label')
    def clean_label_filter(value):
        if not value:
            return ''
        return str(value).replace('-', ' ').replace('_', ' ').title()


    @app.template_filter('format_number')
    def format_number_filter(value):
        try:
            return '{:,.0f}'.format(float(value))
        except Exception:
            return str(value)

    # Register blueprints
    from app.blueprints.main import bp as main_bp
    app.register_blueprint(main_bp)

    from app.blueprints.auth import bp as auth_bp
    app.register_blueprint(auth_bp, url_prefix='/auth')

    from app.blueprints.culture import bp as culture_bp
    app.register_blueprint(culture_bp, url_prefix='/culture')

    from app.blueprints.destinations import bp as destinations_bp
    app.register_blueprint(destinations_bp, url_prefix='/destinations')

    from app.blueprints.hotels import bp as hotels_bp
    app.register_blueprint(hotels_bp, url_prefix='/hotels')

    from app.blueprints.guides import bp as guides_bp
    app.register_blueprint(guides_bp, url_prefix='/guides')

    from app.blueprints.community import bp as community_bp
    app.register_blueprint(community_bp, url_prefix='/community')

    from app.blueprints.trip_planner import bp as planner_bp
    app.register_blueprint(planner_bp, url_prefix='/plan')

    from app.blueprints.wishlist import bp as wishlist_bp
    app.register_blueprint(wishlist_bp, url_prefix='/wishlist')

    from app.blueprints.my_trips import bp as trips_bp
    app.register_blueprint(trips_bp, url_prefix='/my-trips')

    from app.blueprints.reviews import bp as reviews_bp
    app.register_blueprint(reviews_bp, url_prefix='/reviews')

    from app.blueprints.tourism_dashboard import bp as tourism_bp
    app.register_blueprint(tourism_bp, url_prefix='/dashboard/tourism')

    from app.blueprints.business_dashboard import bp as business_bp
    app.register_blueprint(business_bp, url_prefix='/dashboard/business')

    from app.blueprints.admin import bp as admin_bp
    app.register_blueprint(admin_bp, url_prefix='/admin')

    from app.blueprints.safety import bp as safety_bp
    app.register_blueprint(safety_bp)

    from app.blueprints.taxis import bp as taxis_bp
    app.register_blueprint(taxis_bp, url_prefix='/taxis')

    @app.errorhandler(404)
    def page_not_found(e):
        from flask import render_template
        return render_template('errors/404.html', title='Page Not Found (404) — Beyond Tour'), 404

    @app.errorhandler(500)
    def internal_server_error(e):
        from flask import render_template
        return render_template('errors/500.html', title='Server Error (500) — Beyond Tour'), 500

    @app.errorhandler(413)
    def request_entity_too_large(e):
        from flask import request, redirect, url_for, flash, jsonify
        if request.is_json or request.path.endswith('/upload-media') or request.path.endswith('/upload'):
            return jsonify({'error': 'File is too large. Please upload a smaller file or paste a YouTube/video URL.'}), 413
        flash('Uploaded file is too large. Please use smaller photos or paste a YouTube/video URL.', 'warning')
        return redirect(request.referrer or url_for('community.index'))

    # Schema management: use Alembic migrations in production/staging;
    # only auto-sync when AUTO_SYNC_SCHEMA=1 (e.g. ephemeral test DBs).
    if app.config.get('AUTO_SYNC_SCHEMA'):
        with app.app_context():
            _ensure_sqlite_columns()
            db.create_all()
            _seed_new_tables()

    @app.before_request
    def _security_and_activity_hook():
        from datetime import datetime, timedelta
        from flask import request, session, redirect, url_for, render_template_string
        from flask_login import current_user, logout_user
        from app.models import SiteContent

        # 1. Maintenance mode check (admins & auth/static/health always allowed)
        path = request.path or '/'
        if not (path.startswith('/admin') or path.startswith('/auth') or path.startswith('/static') or path.startswith('/health/')):
            try:
                mm = SiteContent.query.filter_by(key='maintenance_mode').first()
                if mm and mm.value.strip().lower() == 'on':
                    if not (current_user.is_authenticated and current_user.role in ('admin', 'tourism_board')):
                        return render_template_string(
                            '<div style="font-family:sans-serif;max-width:520px;margin:80px auto;padding:32px;border:1px solid #ddd;border-radius:16px;text-align:center;">'
                            '<h1>Scheduled Maintenance</h1>'
                            '<p>Beyond Tour is currently undergoing scheduled maintenance. Please check back shortly.</p>'
                            '</div>'
                        ), 503
            except Exception:
                pass

        # 2. Admin inactivity timeout + user activity tracking
        if current_user.is_authenticated:
            session.permanent = True
            now = datetime.utcnow()
            if current_user.role in ('admin', 'tourism_board'):
                last_seen_iso = session.get('_admin_last_active')
                if last_seen_iso:
                    try:
                        last_seen = datetime.fromisoformat(last_seen_iso)
                        if now - last_seen > timedelta(minutes=30):
                            logout_user()
                            session.pop('_admin_last_active', None)
                            return redirect(url_for('auth.login'))
                    except ValueError:
                        pass
                session['_admin_last_active'] = now.isoformat()

            if not current_user.last_active_at or (now - current_user.last_active_at).total_seconds() > 60:
                try:
                    current_user.last_active_at = now
                    db.session.commit()
                except Exception:
                    db.session.rollback()

    return app


def _ensure_sqlite_columns():
    """Add any newly introduced columns to existing tables safely."""
    try:
        from sqlalchemy import text
        if db.engine.dialect.name != 'sqlite':
            if db.engine.dialect.name == 'postgresql':
                db.session.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS google_sub VARCHAR(120)"))
                db.session.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_google_sub ON users (google_sub)"))
                db.session.execute(text("ALTER TABLE users ALTER COLUMN avatar_url TYPE TEXT"))
                db.session.execute(text("ALTER TABLE hotels ALTER COLUMN cover_image_url TYPE TEXT"))
                db.session.execute(text("ALTER TABLE guides ALTER COLUMN profile_image TYPE TEXT"))
                db.session.execute(text("ALTER TABLE taxi_drivers ALTER COLUMN profile_image TYPE TEXT"))
                db.session.execute(text("ALTER TABLE taxi_drivers ALTER COLUMN vehicle_image TYPE TEXT"))
                db.session.execute(text("ALTER TABLE local_businesses ALTER COLUMN cover_image_url TYPE TEXT"))
                db.session.execute(text("ALTER TABLE community_posts ALTER COLUMN media_url TYPE TEXT"))
                db.session.execute(text("ALTER TABLE community_posts ADD COLUMN IF NOT EXISTS views_count INTEGER DEFAULT 0"))
                db.session.execute(text("ALTER TABLE taxi_drivers ADD COLUMN IF NOT EXISTS promo_video_url TEXT"))
                db.session.commit()
            return

        table_updates = {
            'bookings': [
                ('advance_amount', 'INTEGER DEFAULT 0'),
                ('commission_amount', 'INTEGER DEFAULT 0'),
                ('net_payout', 'INTEGER DEFAULT 0'),
            ],
            'users': [
                ('google_sub', 'VARCHAR(120)'),
                ('suspension_reason', 'TEXT'),
                ('last_active_at', 'DATETIME'),
                ('totp_secret', 'VARCHAR(64)'),
                ('two_factor_enabled', 'BOOLEAN DEFAULT 0'),
                ('two_factor_recovery_codes', 'TEXT'),
            ],
            'hotels': [
                ('rejection_reason', 'TEXT'),
                ('promo_video_url', 'TEXT'),
            ],
            'guides': [
                ('featured', 'BOOLEAN DEFAULT 0'),
                ('rejection_reason', 'TEXT'),
                ('promo_video_url', 'TEXT'),
            ],
            'local_businesses': [
                ('gallery_images', 'TEXT'),
                ('promo_video_url', 'TEXT'),
            ],
            'verification_documents': [
                ('file_data', 'BLOB'),
            ],
            'taxi_drivers': [
                ('featured', 'BOOLEAN DEFAULT 0'),
                ('verification_status', "VARCHAR(20) DEFAULT 'pending'"),
                ('rejection_reason', 'TEXT'),
                ('years_experience', 'INTEGER DEFAULT 5'),
                ('languages', "VARCHAR(150) DEFAULT 'Hindi, English'"),
                ('rating', 'FLOAT DEFAULT 4.8'),
                ('trips_completed', 'INTEGER DEFAULT 25'),
                ('features', "VARCHAR(200) DEFAULT 'AC, Roof Carrier, Hill Assist'"),
                ('vehicle_image', 'VARCHAR(500)'),
                ('promo_video_url', 'TEXT'),
            ],
            'audit_logs': [
                ('reason', 'TEXT'),
                ('ip_address', 'VARCHAR(64)'),
            ],
            'community_posts': [
                ('title', 'VARCHAR(220)'),
                ('views_count', 'INTEGER DEFAULT 0'),
            ],
        }
        for table, additions in table_updates.items():
            cols = [row[1] for row in db.session.execute(text(f"PRAGMA table_info({table})")).fetchall()]
            if cols:
                for col_name, col_type in additions:
                    if col_name not in cols:
                        db.session.execute(text(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_type}"))
        db.session.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_google_sub ON users (google_sub)"))
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        import logging
        logging.getLogger(__name__).warning(f'Column sync skipped: {e}')


def _seed_new_tables():
    """One-time seeding of new intelligence tables if they're empty."""
    try:
        from app.models import DestinationBaseline, Destination, TaxiDriver
        if DestinationBaseline.query.count() == 0:
            _seed_baselines()
        if TaxiDriver.query.count() == 0:
            sample_taxis = [
                TaxiDriver(
                    name='Harish Bisht',
                    vehicle_type='SUV',
                    vehicle_model='Toyota Innova Crysta',
                    vehicle_number='UK-04-TA-4821',
                    seating_capacity=6,
                    region='kumaon',
                    district='Nainital',
                    routes_covered='Kathgodam, Nainital, Mukteshwar, Almora, Binsar, Ranikhet',
                    rate_per_day=3200,
                    rate_per_km=18,
                    bio='12+ years driving Kumaon hill routes, safe mountain turns and station pickups from Kathgodam & Pantnagar.',
                    verified=True,
                    is_available=True,
                    status='live',
                ),
                TaxiDriver(
                    name='Dinesh Rawat',
                    vehicle_type='4x4',
                    vehicle_model='Mahindra Scorpio-N 4x4',
                    vehicle_number='UK-07-TA-9134',
                    seating_capacity=6,
                    region='garhwal',
                    district='Rudraprayag',
                    routes_covered='Rishikesh, Devprayag, Chopta, Tungnath, Ukhimath, Guptkashi',
                    rate_per_day=3600,
                    rate_per_km=20,
                    bio='All-weather Garhwal mountain specialist with snow-chain experience for winter Chopta & Auli trips.',
                    verified=True,
                    is_available=True,
                    status='live',
                ),
                TaxiDriver(
                    name='Pankaj Joshi',
                    vehicle_type='Sedan',
                    vehicle_model='Maruti Suzuki Dzire',
                    vehicle_number='UK-01-TA-2209',
                    seating_capacity=4,
                    region='kumaon',
                    district='Almora',
                    routes_covered='Almora, Kasar Devi, Jageshwar, Kausani, Bageshwar',
                    rate_per_day=2400,
                    rate_per_km=14,
                    bio='Comfortable 4-seater mountain cab for couples and solo travelers exploring Almora heritage trails.',
                    verified=True,
                    is_available=True,
                    status='live',
                ),
            ]
            db.session.add_all(sample_taxis)
            db.session.commit()
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning(f'Baseline seeding skipped: {e}')

    try:
        from app.models import PriceBand
        if PriceBand.query.count() == 0:
            from app.services.price_bands import compute_price_bands
            compute_price_bands()
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning(f'Price band seeding skipped: {e}')


def _seed_baselines():
    """Seed crowd baselines with Uttarakhand seasonality data."""
    from app.extensions import db
    from app.models import DestinationBaseline, Destination

    # Tier guide: 1=very quiet, 2=quiet, 3=moderate, 4=busy, 5=very crowded
    # Pattern: peak season Sep-Nov + Mar-May weekends are tier 4-5
    #          monsoon Jun-Aug = tier 2-3; winter Dec-Feb = tier 1-2
    def tier(month, is_weekend):
        if month in (3, 4, 5):    # Spring bloom
            return 4 if is_weekend else 3
        elif month in (6, 7, 8):  # Monsoon
            return 3 if is_weekend else 2
        elif month in (9, 10, 11):  # Peak Himalayan season
            return 5 if is_weekend else 4
        elif month in (12, 1, 2):  # Winter
            return 2 if is_weekend else 1
        return 3

    destinations = Destination.query.all()
    rows = []
    for dest in destinations:
        for month in range(1, 13):
            for day_type, is_wknd in [('weekday', False), ('weekend', True)]:
                rows.append(DestinationBaseline(
                    destination_id=dest.id,
                    month=month,
                    day_type=day_type,
                    expected_tier=tier(month, is_wknd)
                ))
    db.session.bulk_save_objects(rows)
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
