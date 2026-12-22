"""Optional OpenTelemetry export of the execution tree.

The dashboard already receives every step as a node event (start -> updates -> end, with a parent).
This bridge mirrors the same events into OTel spans, so a run also appears as one trace in Jaeger,
Grafana Tempo, Honeycomb or any OTLP backend: request -> supervisor -> agent -> LLM call / MCP tool.

Off unless QA_OTEL_ENDPOINT is set (e.g. http://localhost:4318). Events are already redacted and
clipped before they reach this module, and only scalar attributes are exported.
"""
from __future__ import annotations

import logging
from typing import Any

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import Span as OtelSpan
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter
from opentelemetry.trace import Status, StatusCode

log = logging.getLogger(__name__)

_SCALARS = (bool, int, float)
_MAX_STR = 300
# data keys worth exporting per node (long payloads such as prompts and page text stay in the app)
_KEYS = ("tool", "server", "transport", "model", "provider", "purpose", "chosen", "decided_by", "reason",
         "url", "mode", "attempt", "retries", "timeout_s", "is_error", "chars", "verdict", "check",
         "action", "classification", "cost_usd")


class OtelBridge:
    def __init__(self, exporter: SpanExporter, service_name: str = "agentic-qa-studio", *,
                 processor: Any | None = None):
        self.provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
        self.provider.add_span_processor(processor or BatchSpanProcessor(exporter))
        self.tracer = self.provider.get_tracer("agentic_qa_studio")
        self._spans: dict[tuple[str, str], OtelSpan] = {}          # open spans
        self._ctx: dict[tuple[str, str], trace.SpanContext] = {}    # every span of a live run, open or ended:
        # a child node may start after its parent ended (the supervisor hands off, then the agent starts)

    @classmethod
    def from_endpoint(cls, endpoint: str, service_name: str) -> "OtelBridge":
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        return cls(OTLPSpanExporter(endpoint=endpoint.rstrip("/") + "/v1/traces"), service_name)

    def on_event(self, event: dict[str, Any]) -> None:
        """Called for every persisted event. Never raises: telemetry must not break a run."""
        try:
            if event.get("type") == "node":
                self._node(event["run_id"], event.get("node") or {})
            elif event.get("type") == "run" and event.get("status") in ("completed", "failed", "cancelled",
                                                                          "interrupted"):
                self._end_run(event["run_id"])
        except Exception as exc:  # noqa: BLE001
            log.debug("otel export skipped: %r", exc)

    def _node(self, run_id: str, node: dict[str, Any]) -> None:
        key = (run_id, node.get("id", ""))
        span = self._spans.get(key)
        if span is None and node.get("kind"):  # first event of a node = its start
            parent = self._ctx.get((run_id, node.get("parent_id") or ""))
            ctx = trace.set_span_in_context(trace.NonRecordingSpan(parent)) if parent else None
            start_ns = int(float(node.get("started_at") or 0) * 1e6) or None
            span = self.tracer.start_span(f"{node['kind']}: {node.get('label', '')}"[:120], context=ctx,
                                          start_time=start_ns)
            span.set_attributes({"qa.run_id": run_id, "qa.node_id": key[1], "qa.kind": node["kind"],
                                 "qa.agent": node.get("agent") or ""})
            self._spans[key] = span
            self._ctx[key] = span.get_span_context()
        if span is None:
            return
        self._attributes(span, node.get("data") or {})
        if node.get("ended_at"):
            status = node.get("status", "completed")
            span.set_attribute("qa.status", status)
            if status == "failed":
                span.set_status(Status(StatusCode.ERROR, str(node.get("error") or "")[:_MAX_STR]))
            span.end(end_time=int(float(node["ended_at"]) * 1e6))
            self._spans.pop(key, None)

    @staticmethod
    def _attributes(span: OtelSpan, data: dict[str, Any]) -> None:
        for k in _KEYS:
            v = data.get(k)
            if isinstance(v, _SCALARS) or (isinstance(v, str) and v):
                span.set_attribute(f"qa.{k}", v if not isinstance(v, str) else v[:_MAX_STR])
        tokens = data.get("tokens")
        if isinstance(tokens, dict):  # OpenTelemetry GenAI semantic conventions
            if isinstance(tokens.get("input"), int):
                span.set_attribute("gen_ai.usage.input_tokens", tokens["input"])
            if isinstance(tokens.get("output"), int):
                span.set_attribute("gen_ai.usage.output_tokens", tokens["output"])
        if isinstance(data.get("model"), str):
            span.set_attribute("gen_ai.request.model", data["model"][:_MAX_STR])

    def _end_run(self, run_id: str) -> None:
        """Close whatever a finished run left open (e.g. a cancelled step)."""
        for key in [k for k in self._spans if k[0] == run_id]:
            self._spans.pop(key).end()
        for key in [k for k in self._ctx if k[0] == run_id]:
            del self._ctx[key]

    def shutdown(self) -> None:
        self.provider.shutdown()
