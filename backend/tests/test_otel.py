"""The OpenTelemetry bridge turns execution events into a correctly nested trace."""
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from app.core.events import EventBus
from app.core.otel import OtelBridge
from app.core.store import Store


def _bridge():
    exporter = InMemorySpanExporter()
    return OtelBridge(exporter, processor=SimpleSpanProcessor(exporter)), exporter


def _start(nid, kind, parent=None, **data):
    return {"run_id": "r1", "type": "node", "node": {"id": nid, "parent_id": parent, "kind": kind, "label": nid,
                                                     "agent": "executor", "started_at": 1000.0, "data": data}}


def _end(nid, status="completed", **extra):
    return {"run_id": "r1", "type": "node", "node": {"id": nid, "status": status, "ended_at": 2000.0, **extra}}


def test_nested_spans_with_genai_attributes_and_errors():
    bridge, exp = _bridge()
    bridge.on_event(_start("req", "request", url="http://127.0.0.1:8090/"))
    bridge.on_event(_start("llm1", "llm", "req", model="qwen2.5:3b", prompt="long text not exported"))
    bridge.on_event({"run_id": "r1", "type": "node",
                     "node": {"id": "llm1", "data": {"tokens": {"input": 116, "output": 79}}}})
    bridge.on_event(_end("llm1"))
    bridge.on_event(_start("tool1", "mcp_tool", "req", tool="browser_click"))
    bridge.on_event(_end("tool1", "failed", error="timeout"))
    bridge.on_event(_end("req"))

    spans = {s.attributes["qa.node_id"]: s for s in exp.get_finished_spans()}
    assert set(spans) == {"req", "llm1", "tool1"}
    root, llm, tool = spans["req"], spans["llm1"], spans["tool1"]
    assert llm.parent.span_id == root.context.span_id and tool.parent.span_id == root.context.span_id
    assert llm.context.trace_id == root.context.trace_id
    assert llm.attributes["gen_ai.usage.input_tokens"] == 116 and llm.attributes["gen_ai.request.model"] == "qwen2.5:3b"
    assert "qa.prompt" not in llm.attributes
    assert tool.status.status_code == StatusCode.ERROR and tool.attributes["qa.tool"] == "browser_click"
    assert root.start_time == 1_000_000_000 and root.end_time == 2_000_000_000


def test_child_started_after_its_parent_ended_stays_in_the_same_trace():
    bridge, exp = _bridge()
    bridge.on_event(_start("req", "request"))
    bridge.on_event(_start("sup", "supervisor", "req"))
    bridge.on_event(_end("sup"))
    bridge.on_event(_start("agent", "agent", "sup"))     # hand-off: parent already finished
    bridge.on_event(_end("agent"))
    bridge.on_event(_end("req"))
    spans = {s.attributes["qa.node_id"]: s for s in exp.get_finished_spans()}
    assert spans["agent"].parent.span_id == spans["sup"].context.span_id
    assert len({s.context.trace_id for s in spans.values()}) == 1


def test_run_end_closes_open_spans_and_bad_events_never_raise():
    bridge, exp = _bridge()
    bridge.on_event(_start("req", "request"))
    bridge.on_event({"type": "node"})  # malformed: ignored
    bridge.on_event({"run_id": "r1", "type": "run", "status": "cancelled"})
    assert [s.attributes["qa.node_id"] for s in exp.get_finished_spans()] == ["req"]


async def test_event_bus_calls_listeners(tmp_path):
    store = Store(tmp_path / "x.db")
    await store.open()
    bus = EventBus(store)
    seen = []

    class L:
        def on_event(self, ev):
            seen.append(ev["seq"])

    bus.listeners.append(L())
    await bus.emit("r1", "run", {"status": "running"})
    await bus.emit("r1", "run", {"status": "completed"})
    await store.close()
    assert seen == [1, 2]
