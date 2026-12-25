import os
import shutil
from datetime import timedelta
from dotenv import load_dotenv
from sqlalchemy.pool import NullPool

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
load_dotenv(os.path.join(BASE_DIR, '.env'))


def _default_db_uri() -> str:
    env_uri = (os.environ.get('DATABASE_URL') or '').strip()
    if env_uri:
        # SQLAlchemy 2.0 requires postgresql:// instead of postgres://
        if env_uri.startswith('postgres://'):
            env_uri = 'postgresql://' + env_uri[len('postgres://'):]
        return env_uri
    local_db = os.path.join(BASE_DIR, 'beyond_tour.db')
    if os.environ.get('VERCEL'):
        tmp_db = '/tmp/beyond_tour.db'
        if not os.path.exists(tmp_db) and os.path.exists(local_db):
            shutil.copy2(local_db, tmp_db)
        return 'sqlite:///' + tmp_db
    return 'sqlite:///' + local_db


def build_engine_options(db_uri: str, *, use_external_pooler: bool | None = None) -> dict:
    """Return SQLAlchemy engine options suited to local dev or serverless PgBouncer."""
    if db_uri.startswith('sqlite:'):
        return {}
    if use_external_pooler is None:
        use_external_pooler = bool(os.environ.get('VERCEL') or os.environ.get('USE_EXTERNAL_POOLER', '0') == '1')
    if use_external_pooler:
        # External pooler (PgBouncer/Neon/Supavisor) manages pooling; NullPool prevents leaked idle connections
        return {'poolclass': NullPool}
    return {
        'pool_pre_ping': True,
        'pool_recycle': 300,
        'pool_size': int(os.environ.get('DB_POOL_SIZE', 5)),
        'max_overflow': int(os.environ.get('DB_MAX_OVERFLOW', 5)),
    }


_DB_URI = _default_db_uri()


class Config:
    SECRET_KEY = os.environ.get('SECRET_KEY', 'beyond-tour-sih-secret-dev-key-2024')
    
    SQLALCHEMY_DATABASE_URI = _DB_URI
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = build_engine_options(_DB_URI)
    AUTO_SYNC_SCHEMA = os.environ.get(
        'AUTO_SYNC_SCHEMA',
        '0' if _DB_URI.startswith('postgresql:') else '0',
    ) == '1'
    WTF_CSRF_ENABLED = True

    # Security & Session Hardening
    _HTTPS_ONLY = bool(os.environ.get('VERCEL') or os.environ.get('FORCE_HTTPS', '0') == '1')
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    SESSION_COOKIE_SECURE = _HTTPS_ONLY
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = 'Lax'
    REMEMBER_COOKIE_SECURE = _HTTPS_ONLY
    REMEMBER_COOKIE_DURATION = timedelta(days=14)
    PERMANENT_SESSION_LIFETIME = timedelta(days=7)
    MAX_CONTENT_LENGTH = 25 * 1024 * 1024  # 25 MB max upload size


    GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY', '')
    GOOGLE_MAPS_API_KEY = os.environ.get('GOOGLE_MAPS_API_KEY', '')
    GOOGLE_MAPS_BROWSER_KEY = os.environ.get('GOOGLE_MAPS_BROWSER_KEY', '')
    GOOGLE_MAPS_SERVER_KEY = os.environ.get('GOOGLE_MAPS_SERVER_KEY', '') or GOOGLE_MAPS_API_KEY
    GOOGLE_CLIENT_ID = os.environ.get('GOOGLE_CLIENT_ID', '')
    GOOGLE_CLIENT_SECRET = os.environ.get('GOOGLE_CLIENT_SECRET', '')
    GOOGLE_REDIRECT_URI = os.environ.get('GOOGLE_REDIRECT_URI', '')
    CLOUDINARY_URL = os.environ.get('CLOUDINARY_URL', '')


    OPENWEATHERMAP_API_KEY = os.environ.get('OPENWEATHERMAP_API_KEY', '')
    WEATHER_CACHE_TTL_MINUTES = int(os.environ.get('WEATHER_CACHE_TTL_MINUTES', 60))

    REDIS_URL = os.environ.get('REDIS_URL', '').strip()
    RATELIMIT_STORAGE_URI = os.environ.get('RATELIMIT_STORAGE_URI', '').strip() or REDIS_URL or 'memory://'
    HEALTH_REQUIRE_REDIS = os.environ.get('HEALTH_REQUIRE_REDIS', '0') == '1'
    LOG_LEVEL = os.environ.get('LOG_LEVEL', 'INFO').upper()
    LOG_JSON = os.environ.get('LOG_JSON', '1') == '1'
    SENTRY_DSN = os.environ.get('SENTRY_DSN', '').strip()
    SENTRY_ENVIRONMENT = os.environ.get(
        'SENTRY_ENVIRONMENT',
        'production' if os.environ.get('VERCEL') else 'development',
    )
    SENTRY_TRACES_SAMPLE_RATE = float(os.environ.get('SENTRY_TRACES_SAMPLE_RATE', 0.0))
    OTEL_EXPORTER_OTLP_ENDPOINT = os.environ.get('OTEL_EXPORTER_OTLP_ENDPOINT', '').strip()
    SLO_P95_MS = float(os.environ.get('SLO_P95_MS', 500.0))
    SLO_ERROR_RATE_PCT = float(os.environ.get('SLO_ERROR_RATE_PCT', 1.0))
    SLO_QUEUE_DELAY_S = float(os.environ.get('SLO_QUEUE_DELAY_S', 30.0))

    SOS_SMS_GATEWAY_KEY = os.environ.get('SOS_SMS_GATEWAY_KEY', '')
    FCM_SERVER_KEY = os.environ.get('FCM_SERVER_KEY', '')
    QSTASH_TOKEN = os.environ.get('QSTASH_TOKEN', '').strip()
    QSTASH_URL = os.environ.get('QSTASH_URL', 'https://qstash.upstash.io/v2/publish').strip()
    WEBHOOK_SIGNING_SECRET = os.environ.get('WEBHOOK_SIGNING_SECRET', '').strip()
    LOCATION_SHARE_TTL_HOURS = int(os.environ.get('LOCATION_SHARE_TTL_HOURS', 4))
    ITEMS_PER_PAGE = 12
    STUB_AI = not bool(os.environ.get('GEMINI_API_KEY', ''))
    STUB_MAPS = not bool(os.environ.get('GOOGLE_MAPS_API_KEY', ''))
    STUB_WEATHER = not bool(os.environ.get('OPENWEATHERMAP_API_KEY', ''))

