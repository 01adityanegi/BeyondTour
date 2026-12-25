"""Serverless job queue (Upstash QStash + DB status/retries/DLQ) with SOS priority lane."""
import json
import logging
from datetime import UTC, datetime, timedelta

import requests
from flask import current_app, has_app_context, url_for

from app.extensions import db
from app.models import BackgroundJob
from app.resilience import TIMEOUTS

logger = logging.getLogger(__name__)

HIGH_PRIORITY_TYPES = frozenset({'sos_dispatch'})


def enqueue_job(
    job_type: str,
    payload: dict,
    *,
    priority: str = 'normal',
    idempotency_key: str | None = None,
    max_attempts: int = 3,
) -> BackgroundJob:
    """Enqueue a background job; SOS jobs always receive high priority and bypass normal backlog."""
    if idempotency_key:
        existing = BackgroundJob.query.filter_by(
            job_type=job_type, idempotency_key=idempotency_key
        ).first()
        if existing:
            return existing

    effective_priority = 'high' if job_type in HIGH_PRIORITY_TYPES else priority
    job = BackgroundJob(
        job_type=job_type,
        priority=effective_priority,
        status='queued',
        payload_json=json.dumps(payload, default=str),
        attempts=0,
        max_attempts=max_attempts,
        idempotency_key=idempotency_key,
    )
    db.session.add(job)
    db.session.commit()

    _dispatch_to_qstash(job)
    return job


def _dispatch_to_qstash(job: BackgroundJob) -> bool:
    """Publish job to Upstash QStash when configured; safe no-op otherwise."""
    if not has_app_context():
        return False
    token = (current_app.config.get('QSTASH_TOKEN') or '').strip()
    if not token:
        return False

    qstash_base = current_app.config.get('QSTASH_URL', 'https://qstash.upstash.io/v2/publish').rstrip('/')
    try:
        callback_url = url_for('main.job_callback', _external=True)
        headers = {
            'Authorization': f'Bearer {token}',
            'Content-Type': 'application/json',
            'Upstash-Retries': str(job.max_attempts),
            'X-BeyondTour-Priority': job.priority,
        }
        if job.idempotency_key:
            headers['Upstash-Deduplication-Id'] = f'{job.job_type}:{job.idempotency_key}'

        resp = requests.post(
            f'{qstash_base}/{callback_url}',
            headers=headers,
            json={'job_id': job.id, 'job_type': job.job_type, 'priority': job.priority},
            timeout=TIMEOUTS['qstash'],
        )
        return resp.ok
    except (requests.RequestException, RuntimeError) as exc:
        logger.warning(f'QStash dispatch failed for job #{job.id}: {exc}')
        return False


def process_job_execution(job_id: int, handler) -> BackgroundJob:
    """Execute a queued job with exponential backoff retries and dead-letter transition."""
    job = db.session.get(BackgroundJob, job_id)
    if not job:
        raise ValueError(f'Job {job_id} not found')

    job.status = 'running'
    job.attempts = (job.attempts or 0) + 1
    db.session.commit()

    payload = json.loads(job.payload_json) if job.payload_json else {}
    try:
        result = handler(payload)
        job.status = 'completed'
        job.result_json = json.dumps(result or {}, default=str)
        job.last_error = None
        job.next_retry_at = None
        db.session.commit()
    except Exception as exc:  # noqa: BLE001
        job.last_error = str(exc)[:500]
        if job.attempts >= (job.max_attempts or 3):
            job.status = 'dead_letter'
            job.next_retry_at = None
        else:
            backoff_seconds = (2 ** job.attempts) * 30
            job.status = 'retrying'
            job.next_retry_at = datetime.now(UTC).replace(tzinfo=None) + timedelta(seconds=backoff_seconds)
        db.session.commit()
    return job


def list_dead_letter_jobs(limit: int = 50) -> list[BackgroundJob]:
    return (
        BackgroundJob.query.filter_by(status='dead_letter')
        .order_by(BackgroundJob.updated_at.desc())
        .limit(limit)
        .all()
    )


def retry_dead_letter_job(job_id: int) -> BackgroundJob | None:
    job = db.session.get(BackgroundJob, job_id)
    if not job or job.status != 'dead_letter':
        return None
    job.status = 'queued'
    job.attempts = 0
    job.next_retry_at = None
    job.last_error = None
    db.session.commit()
    _dispatch_to_qstash(job)
    return job
