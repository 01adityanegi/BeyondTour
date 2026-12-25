"""Tests for content-hashed CDN assets, OpenTelemetry log correlation, and SLO metrics."""
import json
import logging
from io import StringIO

from app.extensions import db
from app.logging_utils import RedactingJsonFormatter
from app.metrics import compute_slo_snapshot, record_request_metric
from app.models import User


def test_content_hashed_static_assets_and_cdn_cache_headers(client):
    home = client.get('/')
    assert home.status_code == 200
    html = home.get_data(as_text=True)
    assert '/static/css/tailwind.min.css?v=' in html
    assert '/static/css/main.css?v=' in html
    assert '/static/js/main.js?v=' in html

    asset_resp = client.get('/static/css/main.css?v=test123456')
    assert asset_resp.status_code == 200
    cc = asset_resp.headers.get('Cache-Control') or ''
    assert 'public' in cc
    assert 'max-age=31536000' in cc
    assert 'immutable' in cc
    assert 'Accept-Encoding' in (asset_resp.headers.get('Vary') or '')


def test_otel_trace_id_linked_to_json_log_request_id(app, client):
    stream = StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(RedactingJsonFormatter())
    app.logger.handlers.clear()
    app.logger.addHandler(handler)

    resp = client.get('/health/live', headers={'X-Request-ID': 'otel-req-42'})
    assert resp.status_code == 200
    lines = [line for line in stream.getvalue().strip().splitlines() if line]
    entry = json.loads(lines[-1])
    assert entry['request_id'] == 'otel-req-42'
    assert 'trace_id' in entry and len(entry['trace_id']) == 32
    assert 'span_id' in entry and len(entry['span_id']) == 16


def test_admin_metrics_slo_snapshot_and_alerts(app, client):
    admin = User(name='Metrics Admin', email='metrics_admin@example.com', role='admin')
    db.session.add(admin)
    db.session.commit()

    record_request_metric('/slow-route', 200, 950.0)
    record_request_metric('/err-route', 500, 45.0)

    with client.session_transaction() as sess:
        sess['_user_id'] = str(admin.id)
        sess['_fresh'] = True

    resp = client.get('/admin/metrics')
    assert resp.status_code == 200
    data = resp.get_json()
    assert data['routes']['/slow-route']['p95_ms'] == 950.0
    assert any('/slow-route' in a for a in data['alerts'])

    # Direct compute check
    snap = compute_slo_snapshot()
    assert 'targets' in snap and 'overall' in snap
