"""Content-hashed static asset URL helper for long-lived CDN caching."""
import hashlib
import os

from flask import current_app, url_for

_HASH_CACHE: dict[str, str] = {}


def get_asset_hash(filename: str) -> str:
    """Return a 10-char SHA-256 hash of a static file's contents."""
    cached = _HASH_CACHE.get(filename)
    if cached:
        return cached
    static_folder = current_app.static_folder or os.path.join(current_app.root_path, 'static')
    full_path = os.path.join(static_folder, filename)
    if os.path.isfile(full_path):
        h = hashlib.sha256()
        with open(full_path, 'rb') as f:
            for chunk in iter(lambda: f.read(8192), b''):
                h.update(chunk)
        digest = h.hexdigest()[:10]
        _HASH_CACHE[filename] = digest
        return digest
    return '1'


def asset_url(filename: str) -> str:
    """Generate a static URL with a deterministic content hash (?v=<hash>)."""
    return url_for('static', filename=filename, v=get_asset_hash(filename))
