"""Structured JSON logging with request context and PII/secret redaction."""
import json
import logging
import re
import time
import uuid
from datetime import UTC, datetime

from flask import g, has_request_context, request

REDACTED = '[REDACTED]'

SENSITIVE_KEYS = frozenset({
    'password', 'passwd', 'pwd', 'new_password', 'current_password', 'confirm_password',
    'otp', 'otp_code', 'verification_code', 'totp', 'totp_secret',
    'token', 'access_token', 'refresh_token', 'id_token', 'csrf_token', 'auth_token',
    'authorization', 'secret', 'secret_key', 'api_key', 'apikey', 'cookie', 'session',
    'lat', 'lng', 'latitude', 'longitude', 'coords', 'geolocation', 'location',
    'kyc', 'aadhaar', 'pan', 'passport', 'license_number', 'document_number', 'file_data',
})

_KEY_PATTERN = (
    r'(?:password|passwd|pwd|new_password|current_password|'
    r'otp|otp_code|verification_code|totp|totp_secret|'
    r'access_token|refresh_token|id_token|csrf_token|auth_token|token|'
    r'secret_key|secret|api_key|apikey|'
    r'lat|lng|latitude|longitude|'
    r'aadhaar|pan|passport|license_number|document_number|kyc)'
)
_KV_RE = re.compile(
    rf'(["\']?{_KEY_PATTERN}["\']?\s*[:=]\s*)(["\']?)([^"\'\s,}}\]]+)\2',
    re.IGNORECASE,
)
_BEARER_RE = re.compile(r'(Bearer\s+)[A-Za-z0-9\-._~+/]+=*', re.IGNORECASE)
_REQUEST_ID_RE = re.compile(r'^[A-Za-z0-9_\-]{1,64}$')


def redact_string(text: str) -> str:
    """Redact sensitive key=value pairs and Bearer tokens in log messages."""
    if not text:
        return text
    masked = _BEARER_RE.sub(rf'\1{REDACTED}', text)
    masked = _KV_RE.sub(rf'\1\2{REDACTED}\2', masked)
    return masked


def redact_mapping(data):
    """Recursively redact sensitive keys in mappings and lists."""
    if isinstance(data, dict):
        cleaned = {}
        for k, v in data.items():
            key_lower = str(k).lower()
            if key_lower in SENSITIVE_KEYS or any(
                s in key_lower for s in ('password', 'secret', 'token', 'otp', 'kyc', 'aadhaar')
            ):
                cleaned[k] = REDACTED
            else:
                cleaned[k] = redact_mapping(v)
        return cleaned
    if isinstance(data, list):
        return [redact_mapping(item) for item in data]
    if isinstance(data, str):
        return redact_string(data)
    return data


class RedactingJsonFormatter(logging.Formatter):
    """Format log records as single-line JSON with request metadata and redaction."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            'timestamp': datetime.now(UTC).isoformat(),
            'level': record.levelname,
            'logger': record.name,
            'message': redact_string(record.getMessage()),
        }

        if has_request_context():
            payload['request_id'] = getattr(g, 'request_id', None)
            payload['method'] = request.method
            payload['route'] = request.url_rule.rule if request.url_rule else request.path
            payload['path'] = request.path

        from app.tracing import get_current_trace_ids
        trace_ids = get_current_trace_ids()
        if trace_ids:
            payload.update(trace_ids)

        for field in ('request_id', 'method', 'route', 'path', 'status', 'duration_ms'):
            val = getattr(record, field, None)
            if val is not None:
                payload[field] = val

        extra_data = getattr(record, 'extra_data', None)
        if isinstance(extra_data, dict):
            payload['extra'] = redact_mapping(extra_data)

        if record.exc_info:
            payload['exception'] = redact_string(self.formatException(record.exc_info))

        return json.dumps(payload, default=str)


def configure_logging(app) -> None:
    """Attach structured JSON handler and request lifecycle hooks to the Flask app."""
    level_name = app.config.get('LOG_LEVEL', 'INFO')
    level = getattr(logging, level_name, logging.INFO)
    use_json = app.config.get('LOG_JSON', True)

    handler = logging.StreamHandler()
    if use_json:
        handler.setFormatter(RedactingJsonFormatter())
    else:
        handler.setFormatter(logging.Formatter('[%(asctime)s] %(levelname)s in %(module)s: %(message)s'))

    app.logger.handlers.clear()
    app.logger.addHandler(handler)
    app.logger.setLevel(level)
    app.logger.propagate = False

    # Suppress noisy werkzeug access logs when JSON logging is enabled
    if use_json:
        logging.getLogger('werkzeug').setLevel(logging.WARNING)

    @app.before_request
    def _start_request_logging():
        incoming_id = (request.headers.get('X-Request-ID') or '').strip()
        if incoming_id and _REQUEST_ID_RE.match(incoming_id):
            g.request_id = incoming_id
        else:
            g.request_id = uuid.uuid4().hex
        g.request_start_time = time.perf_counter()

    @app.after_request
    def _finish_request_logging(response):
        req_id = getattr(g, 'request_id', None)
        if req_id:
            response.headers['X-Request-ID'] = req_id

        start = getattr(g, 'request_start_time', None)
        duration_ms = round((time.perf_counter() - start) * 1000, 2) if start is not None else None
        route = request.url_rule.rule if request.url_rule else request.path

        from app.metrics import record_request_metric
        record_request_metric(route, response.status_code, duration_ms)

        app.logger.info(
            'request_completed',
            extra={
                'request_id': req_id,
                'method': request.method,
                'route': route,
                'path': request.path,
                'status': response.status_code,
                'duration_ms': duration_ms,
            },
        )
        return response
