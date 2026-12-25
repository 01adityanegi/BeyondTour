"""Central Role-Based Access Control (RBAC), permission matrix, and ownership guards."""
from functools import wraps

from flask import abort, jsonify, request
from flask_login import current_user, login_required

ALL_ROLES = frozenset({
    'tourist',
    'hotel_owner',
    'guide',
    'taxi_driver',
    'local_business',
    'admin',
    'tourism_board',
})

ROLE_ALIASES = {
    'traveler': 'tourist',
    'business': 'local_business',
}

# Deny-by-default permission matrix
PERMISSION_MATRIX = {
    'trip:plan_ai': frozenset(ALL_ROLES),
    'booking:create': frozenset(ALL_ROLES),
    'community:post': frozenset(ALL_ROLES),
    'sos:trigger': frozenset(ALL_ROLES),
    'hotel:manage': frozenset({'hotel_owner', 'admin'}),
    'guide:manage': frozenset({'guide', 'admin'}),
    'taxi:manage': frozenset({'taxi_driver', 'admin'}),
    'business:manage': frozenset({'local_business', 'hotel_owner', 'admin'}),
    'tourism:analytics': frozenset({'tourism_board', 'admin'}),
    'admin:panel': frozenset({'admin'}),
    'feature_flags:manage': frozenset({'admin'}),
    'kyc:view': frozenset({'admin', 'tourism_board'}),
}


def normalize_role(role: str | None) -> str:
    """Normalize legacy/alias role names to canonical RBAC role."""
    r = (role or '').strip().lower()
    return ROLE_ALIASES.get(r, r)


def has_permission(user, permission: str) -> bool:
    """Deny-by-default permission check for a user object."""
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if not getattr(user, 'is_active_account', True):
        return False
    allowed = PERMISSION_MATRIX.get(permission)
    if not allowed:
        return False
    return normalize_role(getattr(user, 'role', None)) in allowed


def require_roles(*roles: str):
    """Decorator requiring authentication and membership in one of the allowed roles."""
    allowed = frozenset(normalize_role(r) for r in roles)

    def decorator(fn):
        @wraps(fn)
        @login_required
        def wrapper(*args, **kwargs):
            if not getattr(current_user, 'is_active_account', True):
                abort(403)
            if normalize_role(getattr(current_user, 'role', None)) not in allowed:
                if request.is_json or request.path.startswith('/api/'):
                    return jsonify({'error': 'Forbidden: insufficient role permissions'}), 403
                abort(403)
            return fn(*args, **kwargs)

        return wrapper

    return decorator


def require_permission(permission: str):
    """Decorator enforcing deny-by-default PERMISSION_MATRIX lookup."""

    def decorator(fn):
        @wraps(fn)
        @login_required
        def wrapper(*args, **kwargs):
            if not has_permission(current_user, permission):
                if request.is_json or request.path.startswith('/api/'):
                    return jsonify({'error': f'Forbidden: missing permission {permission}'}), 403
                abort(403)
            return fn(*args, **kwargs)

        return wrapper

    return decorator


def assert_owner_or_admin(owner_user_id: int | None, *, allow_roles: tuple[str, ...] = ('admin',)) -> None:
    """Abort 403 unless current_user owns the record or holds an override role."""
    if not current_user.is_authenticated:
        abort(401)
    user_role = normalize_role(getattr(current_user, 'role', None))
    if user_role in {normalize_role(r) for r in allow_roles}:
        return
    if owner_user_id is None or int(current_user.id) != int(owner_user_id):
        abort(403)
