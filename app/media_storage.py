"""Unified serverless-safe media upload helper backed by Cloudinary."""
import hashlib
import logging
import os
import time
from urllib.parse import urlparse

import requests
from flask import current_app

from app.resilience import TIMEOUTS, get_breaker

logger = logging.getLogger(__name__)


def upload_to_cloudinary(
    raw_bytes: bytes,
    filename: str,
    *,
    folder: str = 'beyondtour/media',
    resource_type: str = 'image',
) -> str | None:
    """Upload bytes to Cloudinary with bounded timeouts and Redis circuit breaker."""
    cloudinary_url = (current_app.config.get('CLOUDINARY_URL') or '').strip()
    if not cloudinary_url.startswith('cloudinary://'):
        return None

    breaker = get_breaker('cloudinary')
    if not breaker.allow_request():
        return None

    try:
        parsed = urlparse(cloudinary_url)
        cloud_name = parsed.hostname
        api_key = parsed.username
        api_secret = parsed.password
        if not (cloud_name and api_key and api_secret):
            return None

        timestamp = int(time.time())
        to_sign = f'folder={folder}&timestamp={timestamp}{api_secret}'
        signature = hashlib.sha1(to_sign.encode('utf-8')).hexdigest()
        resp = requests.post(
            f'https://api.cloudinary.com/v1_1/{cloud_name}/{resource_type}/upload',
            data={
                'api_key': api_key,
                'timestamp': str(timestamp),
                'folder': folder,
                'signature': signature,
            },
            files={'file': (filename, raw_bytes)},
            timeout=TIMEOUTS['cloudinary'],
        )
        if resp.ok:
            breaker.record_success()
            return resp.json().get('secure_url')
        breaker.record_failure()
    except (requests.RequestException, ValueError, OSError) as exc:
        breaker.record_failure()
        logger.warning(f'Cloudinary upload failed for {filename}: {exc}')
    return None


def is_serverless_runtime() -> bool:
    return bool(os.environ.get('VERCEL') or os.environ.get('VERCEL_ENV'))
