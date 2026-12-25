"""Optional OpenTelemetry link. Marks the active span with ids only, never with captured values."""
import sys


def current_trace_id() -> str | None:
    trace = sys.modules.get("opentelemetry.trace")     # used only if the application already loaded it
    if trace is None:
        return None
    context = trace.get_current_span().get_span_context()
    return f"{context.trace_id:032x}" if context.is_valid else None


def link(event: dict) -> None:
    trace = sys.modules.get("opentelemetry.trace")
    if trace is not None:
        trace.get_current_span().add_event("runtimelens.snapshot", {
            "runtimelens.event_id": event["event_id"], "runtimelens.probe_id": event["probe_id"]})
