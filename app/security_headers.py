"""HTTP security headers, CSP, and private-page cache isolation middleware."""
from flask import request
from flask_login import current_user

_PRIVATE_PATH_PREFIXES = (
    '/admin',
    '/auth',
    '/dashboard',
    '/my-trips',
    '/wishlist',
    '/guides/inbox',
    '/taxis/inbox',
    '/taxis/dashboard',
    '/safety/contacts',
    '/safety/sos',
)

CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline' 'unsafe-eval' "
    "https://cdn.tailwindcss.com https://unpkg.com https://cdn.jsdelivr.net "
    "https://maps.googleapis.com https://maps.gstatic.com; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://cdn.tailwindcss.com; "
    "font-src 'self' https://fonts.gstatic.com data:; "
    "img-src 'self' data: blob: https://res.cloudinary.com https://images.unsplash.com "
    "https://*.googleusercontent.com https://maps.googleapis.com https://maps.gstatic.com "
    "https://img.youtube.com https://i.ytimg.com; "
    "media-src 'self' blob: data: https://res.cloudinary.com; "
    "frame-src 'self' https://www.youtube.com https://www.youtube-nocookie.com https://www.instagram.com; "
    "connect-src 'self' https://maps.googleapis.com https://api.openweathermap.org; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'none';"
)


def register_security_headers(app) -> None:
    """Attach security headers and CSP to every HTTP response."""

    @app.after_request
    def _add_security_headers(response):
        response.headers.setdefault('X-Content-Type-Options', 'nosniff')
        response.headers.setdefault('X-Frame-Options', 'DENY')
        response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
        response.headers.setdefault('Permissions-Policy', 'geolocation=(self), camera=(), microphone=()')
        response.headers.setdefault('Cross-Origin-Opener-Policy', 'same-origin-allow-popups')
        response.headers.setdefault('Content-Security-Policy', CSP_POLICY)

        if request.is_secure or app.config.get('SESSION_COOKIE_SECURE'):
            response.headers.setdefault(
                'Strict-Transport-Security',
                'max-age=31536000; includeSubDomains',
            )

        # Never allow shared/CDN caches to store private or authenticated pages
        path = request.path or '/'
        is_private = (
            getattr(current_user, 'is_authenticated', False)
            or any(path.startswith(p) for p in _PRIVATE_PATH_PREFIXES)
        )
        if is_private:
            response.headers['Cache-Control'] = 'private, no-store, max-age=0'
            response.headers['Pragma'] = 'no-cache'
            response.headers.add('Vary', 'Cookie')
        elif path.startswith('/static/') and request.args.get('v'):
            response.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
            response.headers.add('Vary', 'Accept-Encoding')

        return response
