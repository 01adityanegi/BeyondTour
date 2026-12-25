"""PostgreSQL Row Level Security (RLS) per-transaction SET LOCAL context."""
from flask import g, has_request_context, request
from flask_login import current_user
from sqlalchemy import event, text

RLS_USER_OWNED_TABLES = (
    'bookings',
    'trips',
    'wishlist',
    'guide_messages',
    'taxi_messages',
    'verification_documents',
    'emergency_contacts',
    'sos_alerts',
)


def get_rls_context() -> tuple[str, str, str]:
    """Return (user_id, role, share_token) for the current request/transaction."""
    uid = '0'
    role = 'anon'
    share_token = ''

    if has_request_context():
        try:
            if current_user.is_authenticated:
                uid = str(int(current_user.id))
                role = (getattr(current_user, 'role', '') or 'tourist').strip().lower()
        except (AttributeError, RuntimeError, TypeError, ValueError):
            uid = '0'
            role = 'anon'

        # Public location share link context (/safety/share/<token>)
        share_token = getattr(g, 'rls_share_token', '') or ''
        if not share_token and request.endpoint == 'safety.view_shared_location':
            view_args = request.view_args or {}
            tok = str(view_args.get('token') or '')
            # Token format: '<user_id>_<expiry>_<hmac>' -> expose user_id only for public share lookup
            prefix = tok.split('_', 1)[0]
            if prefix.isdigit():
                share_token = prefix

    return uid, role, share_token


def register_rls_hooks(db) -> None:
    """Attach SQLAlchemy after_begin listener to set PostgreSQL SET LOCAL variables per transaction."""

    @event.listens_for(db.session, 'after_begin')
    def _set_local_rls_vars(session, transaction, connection):
        if connection.dialect.name != 'postgresql':
            return
        uid, role, share_token = get_rls_context()
        connection.execute(
            text(
                "SELECT "
                "set_config('app.current_user_id', :uid, true), "
                "set_config('app.current_user_role', :role, true), "
                "set_config('app.share_token', :share_token, true)"
            ),
            {'uid': uid, 'role': role, 'share_token': share_token},
        )
