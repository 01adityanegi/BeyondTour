"""Sentry error tracking setup with strict PII and secret scrubbing."""
from app.logging_utils import REDACTED, redact_mapping, redact_string

_SCRUB_HEADERS = frozenset({'authorization', 'cookie', 'set-cookie', 'x-csrf-token', 'x-csrftoken'})


def scrub_sentry_event(event, hint=None):
    """Strip personal data, auth headers, tokens, OTPs, location, and KYC fields before sending."""
    if not isinstance(event, dict):
        return event

    # Remove user PII (email, IP, username) while keeping opaque id if present
    user = event.get('user')
    if isinstance(user, dict):
        event['user'] = {'id': user.get('id')} if user.get('id') is not None else {}

    req = event.get('request')
    if isinstance(req, dict):
        headers = req.get('headers')
        if isinstance(headers, dict):
            req['headers'] = {
                k: (REDACTED if str(k).lower() in _SCRUB_HEADERS else redact_string(str(v)))
                for k, v in headers.items()
            }
        if 'cookies' in req:
            req['cookies'] = REDACTED
        if 'data' in req:
            req['data'] = redact_mapping(req['data'])
        if isinstance(req.get('query_string'), str):
            req['query_string'] = redact_string(req['query_string'])

    if 'extra' in event:
        event['extra'] = redact_mapping(event['extra'])
    if 'contexts' in event:
        event['contexts'] = redact_mapping(event['contexts'])

    exception = event.get('exception')
    if isinstance(exception, dict) and isinstance(exception.get('values'), list):
        for exc_val in exception['values']:
            if isinstance(exc_val, dict) and isinstance(exc_val.get('value'), str):
                exc_val['value'] = redact_string(exc_val['value'])

    return event


def init_sentry(app) -> bool:
    """Initialize Sentry SDK when SENTRY_DSN is configured."""
    dsn = (app.config.get('SENTRY_DSN') or '').strip()
    if not dsn:
        return False

    import sentry_sdk
    from sentry_sdk.integrations.flask import FlaskIntegration

    sentry_sdk.init(
        dsn=dsn,
        integrations=[FlaskIntegration()],
        environment=app.config.get('SENTRY_ENVIRONMENT', 'development'),
        traces_sample_rate=float(app.config.get('SENTRY_TRACES_SAMPLE_RATE', 0.0)),
        send_default_pii=False,
        before_send=scrub_sentry_event,
    )
    return True
