"""OpenTelemetry tracing setup linked to request_id with serverless force_flush."""
import os
from contextlib import contextmanager

from flask import g, has_request_context, request
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

_TRACER_INITIALIZED = False


def init_tracing(app) -> TracerProvider:
    """Initialize OpenTelemetry TracerProvider and optional OTLP HTTP exporter."""
    global _TRACER_INITIALIZED
    if not _TRACER_INITIALIZED:
        env_name = app.config.get('SENTRY_ENVIRONMENT', 'development')
        resource = Resource(attributes={
            'service.name': 'beyondtour',
            'deployment.environment': env_name,
        })
        provider = TracerProvider(resource=resource)
        otlp_endpoint = (app.config.get('OTEL_EXPORTER_OTLP_ENDPOINT') or '').strip()
        if otlp_endpoint:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
                OTLPSpanExporter,
            )
            exporter = OTLPSpanExporter(endpoint=otlp_endpoint)
            provider.add_span_processor(BatchSpanProcessor(exporter))
        trace.set_tracer_provider(provider)
        _TRACER_INITIALIZED = True

    @app.before_request
    def _start_request_span():
        tracer = trace.get_tracer('beyondtour.http')
        route = request.url_rule.rule if request.url_rule else request.path
        span = tracer.start_span(f'{request.method} {route}')
        span.set_attribute('http.method', request.method)
        span.set_attribute('http.route', route)
        if getattr(g, 'request_id', None):
            span.set_attribute('beyondtour.request_id', g.request_id)
        g._otel_span = span
        g._otel_ctx_token = trace.context_api.attach(trace.set_span_in_context(span))

    @app.teardown_request
    def _end_request_span(exc):
        span = getattr(g, '_otel_span', None)
        token = getattr(g, '_otel_ctx_token', None)
        if span is not None:
            if exc is not None:
                span.record_exception(exc)
            span.end()
        if token is not None:
            trace.context_api.detach(token)
        if os.environ.get('VERCEL') or app.config.get('OTEL_FORCE_FLUSH'):
            provider = trace.get_tracer_provider()
            if hasattr(provider, 'force_flush'):
                provider.force_flush(timeout_millis=1500)

    return trace.get_tracer_provider()


def get_current_trace_ids() -> dict[str, str]:
    """Return hex trace_id and span_id for log correlation."""
    span = trace.get_current_span()
    ctx = span.get_span_context() if span else None
    if ctx and ctx.is_valid:
        return {
            'trace_id': format(ctx.trace_id, '032x'),
            'span_id': format(ctx.span_id, '016x'),
        }
    return {}


@contextmanager
def trace_span(name: str, attributes: dict | None = None):
    """Context manager for DB, Redis, job, and external API spans."""
    tracer = trace.get_tracer('beyondtour')
    with tracer.start_as_current_span(name) as span:
        if has_request_context() and getattr(g, 'request_id', None):
            span.set_attribute('beyondtour.request_id', g.request_id)
        if attributes:
            for k, v in attributes.items():
                if v is not None:
                    span.set_attribute(k, v)
        yield span
