"""Route p95 latency, 5xx error rate, and job queue delay SLO monitoring."""
import logging
from collections import defaultdict, deque
from datetime import UTC, datetime

from flask import current_app
from sqlalchemy.exc import SQLAlchemyError

logger = logging.getLogger(__name__)

# Bounded per-route rolling window (200 samples/route)
_ROUTE_SAMPLES: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=200))
_ROUTE_COUNTS: dict[str, dict[str, int]] = defaultdict(lambda: {'total': 0, 'errors_5xx': 0})


def record_request_metric(route: str, status_code: int, duration_ms: float | None) -> None:
    if duration_ms is not None:
        _ROUTE_SAMPLES[route].append(float(duration_ms))
    _ROUTE_COUNTS[route]['total'] += 1
    if status_code >= 500:
        _ROUTE_COUNTS[route]['errors_5xx'] += 1


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, round((pct / 100.0) * (len(ordered) - 1))))
    return round(ordered[idx], 2)


def compute_slo_snapshot() -> dict:
    """Compute per-route p95 latency, error rate, queue delay, and SLO alert flags."""
    p95_target = float(current_app.config.get('SLO_P95_MS', 500.0))
    err_target = float(current_app.config.get('SLO_ERROR_RATE_PCT', 1.0))
    delay_target = float(current_app.config.get('SLO_QUEUE_DELAY_S', 30.0))

    routes = {}
    alerts = []
    total_reqs = 0
    total_5xx = 0

    for route, samples in _ROUTE_SAMPLES.items():
        counts = _ROUTE_COUNTS[route]
        req_n = counts['total']
        err_n = counts['errors_5xx']
        total_reqs += req_n
        total_5xx += err_n
        p95 = _percentile(list(samples), 95.0)
        err_pct = round((err_n / req_n) * 100.0, 2) if req_n else 0.0
        routes[route] = {
            'requests': req_n,
            'errors_5xx': err_n,
            'error_rate_pct': err_pct,
            'p95_ms': p95,
        }
        if p95 > p95_target:
            alerts.append(f'SLO breach: {route} p95={p95}ms > {p95_target}ms')

    overall_err_pct = round((total_5xx / total_reqs) * 100.0, 2) if total_reqs else 0.0
    if overall_err_pct > err_target:
        alerts.append(f'SLO breach: error_rate={overall_err_pct}% > {err_target}%')

    # Queue delay across pending/retrying jobs
    max_queue_delay_s = 0.0
    dlq_count = 0
    try:
        from app.models import BackgroundJob
        now = datetime.now(UTC).replace(tzinfo=None)
        pending = BackgroundJob.query.filter(BackgroundJob.status.in_(['queued', 'retrying'])).all()
        for job in pending:
            if job.created_at:
                delay = (now - job.created_at).total_seconds()
                if delay > max_queue_delay_s:
                    max_queue_delay_s = round(delay, 2)
        dlq_count = BackgroundJob.query.filter_by(status='dead_letter').count()
    except (SQLAlchemyError, RuntimeError) as exc:
        logger.warning(f'Queue delay metric query skipped: {exc}')

    if max_queue_delay_s > delay_target:
        alerts.append(f'SLO breach: max_queue_delay={max_queue_delay_s}s > {delay_target}s')
    if dlq_count > 0:
        alerts.append(f'Alert: {dlq_count} job(s) in dead_letter queue')

    return {
        'targets': {
            'p95_ms': p95_target,
            'error_rate_pct': err_target,
            'queue_delay_s': delay_target,
        },
        'overall': {
            'requests': total_reqs,
            'errors_5xx': total_5xx,
            'error_rate_pct': overall_err_pct,
            'max_queue_delay_s': max_queue_delay_s,
            'dead_letter_jobs': dlq_count,
        },
        'routes': routes,
        'alerts': alerts,
    }
