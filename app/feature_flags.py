"""Runtime feature flags backed by SiteContent with safe defaults."""
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db
from app.models import SiteContent

FLAG_PREFIX = 'flag:'

# Safe defaults used when a flag is not yet stored in DB or DB is unavailable
DEFAULT_FLAGS = {
    'maintenance_mode': {
        'default': False,
        'description': 'Put public site into maintenance mode (admins still allowed).',
        'key': 'maintenance_mode',
    },
    'enable_ai_trip_planner': {
        'default': True,
        'description': 'Enable Gemini AI trip planner (falls back to stub itinerary when off).',
    },
    'enable_google_oauth': {
        'default': True,
        'description': 'Enable Google OAuth login/signup.',
    },
    'enable_community_uploads': {
        'default': True,
        'description': 'Allow community photo/video uploads.',
    },
    'enable_sos_alerts': {
        'default': True,
        'description': 'Enable SOS alert submission.',
    },
    'enable_hotel_bookings': {
        'default': True,
        'description': 'Enable new hotel booking requests.',
    },
    'enable_taxi_bookings': {
        'default': True,
        'description': 'Enable new mountain taxi booking requests.',
    },
}

_TRUE_VALUES = {'1', 'true', 'yes', 'on', 'enabled'}
_FALSE_VALUES = {'0', 'false', 'no', 'off', 'disabled'}


def _storage_key(name: str) -> str:
    meta = DEFAULT_FLAGS.get(name, {})
    return meta.get('key') or f'{FLAG_PREFIX}{name}'


def _parse_bool(raw_value: str | None, default: bool) -> bool:
    if raw_value is None:
        return default
    norm = str(raw_value).strip().lower()
    if norm in _TRUE_VALUES:
        return True
    if norm in _FALSE_VALUES:
        return False
    return default


def is_enabled(name: str, default: bool | None = None) -> bool:
    """Return current flag state from DB, falling back safely to default on any error."""
    meta = DEFAULT_FLAGS.get(name, {})
    fallback = meta.get('default', False) if default is None else bool(default)
    try:
        row = SiteContent.query.filter_by(key=_storage_key(name)).first()
        if not row:
            return fallback
        return _parse_bool(row.value, fallback)
    except (SQLAlchemyError, RuntimeError):
        return fallback


def set_flag(name: str, enabled: bool, description: str | None = None) -> bool:
    """Persist a feature flag toggle in SiteContent without redeploying."""
    key = _storage_key(name)
    meta = DEFAULT_FLAGS.get(name, {})
    desc = description or meta.get('description', f'Feature flag {name}')
    val = 'on' if enabled else 'off'

    row = SiteContent.query.filter_by(key=key).first()
    if not row:
        row = SiteContent(key=key, value=val, description=desc)
        db.session.add(row)
    else:
        row.value = val
        if desc and not row.description:
            row.description = desc
    db.session.commit()
    return bool(enabled)


def get_all_flags() -> dict:
    """Return all known flags with their effective value, default, and source."""
    stored = {}
    try:
        keys = [_storage_key(name) for name in DEFAULT_FLAGS]
        rows = SiteContent.query.filter(SiteContent.key.in_(keys)).all()
        stored = {r.key: r.value for r in rows}
    except (SQLAlchemyError, RuntimeError):
        stored = {}

    result = {}
    for name, meta in DEFAULT_FLAGS.items():
        key = _storage_key(name)
        default = bool(meta['default'])
        if key in stored:
            enabled = _parse_bool(stored[key], default)
            source = 'db'
        else:
            enabled = default
            source = 'default'
        result[name] = {
            'enabled': enabled,
            'default': default,
            'description': meta['description'],
            'source': source,
        }
    return result
