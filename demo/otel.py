"""Plain OpenTelemetry SDK setup: spans and correlated logs over OTLP/HTTP."""
import logging

from opentelemetry import trace
from opentelemetry._logs import set_logger_provider
from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.logging.handler import LoggingHandler
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator


def configure(service: str):
    resource = Resource.create({"service.name": service})
    traces = TracerProvider(resource=resource)
    traces.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(), schedule_delay_millis=500))
    trace.set_tracer_provider(traces)
    logs = LoggerProvider(resource=resource)
    logs.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter(), schedule_delay_millis=500))
    set_logger_provider(logs)
    logger = logging.getLogger(service)
    logger.addHandler(LoggingHandler(logger_provider=logs))
    return trace.get_tracer(service), logger


def server_span(tracer, request):
    parent = TraceContextTextMapPropagator().extract(dict(request.headers))
    return tracer.start_as_current_span(f"{request.method} {request.url.path}", context=parent, kind=trace.SpanKind.SERVER)
