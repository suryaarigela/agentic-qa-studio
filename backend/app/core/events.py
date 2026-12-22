"""Execution event model, per-run event bus and span tracer.

Every observable step (agent, LLM call, tool selection, MCP call, RAG query,
routing decision, approval) is a *node* in an execution tree. Nodes are
emitted as patch events (started -> updated -> completed/failed) and edges
describe routing and data hand-offs between agents. Events are persisted
(history + replay) and fanned out to live SSE subscribers.
"""
from __future__ import annotations

import asyncio
import time
import uuid
from collections import defaultdict
from typing import Any, Literal

from app.core.security import redact
from app.core.store import Store

NodeKind = Literal[
    "request", "supervisor", "agent", "task", "llm", "tool_selection", "mcp_client",
    "mcp_server", "mcp_tool", "tool_response", "agent_output", "rag", "routing",
    "approval", "guardrail", "report",
]
NodeStatus = Literal["pending", "running", "completed", "failed", "awaiting_approval", "skipped"]

_PREVIEW = 4000


def _clip(value: Any, limit: int = _PREVIEW) -> Any:
    """Keep event payloads bounded so the dashboard stays fast."""
    if isinstance(value, str):
        return value if len(value) <= limit else value[:limit] + f"… [{len(value) - limit} chars truncated]"
    if isinstance(value, dict):
        return {k: _clip(v, limit) for k, v in value.items()}
    if isinstance(value, list):
        return [_clip(v, limit) for v in value[:200]]
    return value


class EventBus:
    """Persists events and fans them out to SSE subscribers, per run."""

    def __init__(self, store: Store):
        self.store = store
        self._seq: dict[str, int] = defaultdict(int)
        self._subs: dict[str, set[asyncio.Queue]] = defaultdict(set)
        self._lock = asyncio.Lock()
        self.listeners: list[Any] = []  # e.g. the OpenTelemetry bridge: called with every event

    async def emit(self, run_id: str, type_: str, payload: dict[str, Any]) -> dict[str, Any]:
        async with self._lock:  # strict ordering per process
            if run_id not in self._seq:  # continue the sequence of a run resumed after a restart
                self._seq[run_id] = await self.store.max_seq(run_id)
            self._seq[run_id] += 1
            seq = self._seq[run_id]
            event = {"run_id": run_id, "seq": seq, "ts": time.time() * 1000, "type": type_,
                     **redact(_clip(payload))}
            await self.store.add_event(run_id, seq, event["ts"], event)
        for q in list(self._subs[run_id]):
            q.put_nowait(event)
        for listener in self.listeners:
            listener.on_event(event)
        return event

    def subscribe(self, run_id: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        self._subs[run_id].add(q)
        return q

    def unsubscribe(self, run_id: str, q: asyncio.Queue) -> None:
        self._subs[run_id].discard(q)


class Span:
    """One node of the execution tree."""

    def __init__(self, tracer: "Tracer", node_id: str, kind: str, parent_id: str | None):
        self.tracer, self.id, self.kind, self.parent_id = tracer, node_id, kind, parent_id
        self.started = time.time()
        self.closed = False

    async def update(self, status: str | None = None, **data: Any) -> None:
        node: dict[str, Any] = {"id": self.id, "data": data}
        if status:
            node["status"] = status
        await self.tracer.bus.emit(self.tracer.run_id, "node", {"node": node})

    async def end(self, status: NodeStatus = "completed", error: str | None = None, **data: Any) -> None:
        if self.closed:
            return
        self.closed = True
        self.tracer.open.pop(self.id, None)
        ended = time.time()
        node = {"id": self.id, "status": status, "ended_at": ended * 1000,
                "duration_ms": round((ended - self.started) * 1000, 1), "data": data}
        if error:
            node["error"] = error
        await self.tracer.bus.emit(self.tracer.run_id, "node", {"node": node})

    async def fail(self, error: str, **data: Any) -> None:
        await self.end("failed", error=error, **data)


class Tracer:
    """Creates spans for one run. Passed through the agent runtime context."""

    def __init__(self, bus: EventBus, run_id: str):
        self.bus, self.run_id = bus, run_id
        self.open: dict[str, Span] = {}

    async def start(self, kind: NodeKind, label: str, parent: Span | str | None = None, *,
                    agent: str | None = None, status: NodeStatus = "running", **data: Any) -> Span:
        parent_id = parent.id if isinstance(parent, Span) else parent
        node_id = f"{kind}-{uuid.uuid4().hex[:8]}"
        span = Span(self, node_id, kind, parent_id)
        self.open[node_id] = span
        await self.bus.emit(self.run_id, "node", {"node": {
            "id": node_id, "parent_id": parent_id, "kind": kind, "label": label, "agent": agent,
            "status": status, "started_at": span.started * 1000, "data": data,
        }})
        return span

    async def finish(self, node_id: str, status: NodeStatus = "completed", **data: Any) -> None:
        """End a span known only by id (e.g. one created in an earlier graph step)."""
        span = self.open.get(node_id)
        if span:
            await span.end(status, **data)

    async def close_open(self, status: NodeStatus, reason: str) -> None:
        """On cancel/failure, settle every still-running node so the graph is consistent."""
        for span in sorted(self.open.values(), key=lambda s: -s.started):
            await span.end(status, error=reason)

    async def edge(self, source: Span | str, target: Span | str, kind: str, label: str = "") -> None:
        s = source.id if isinstance(source, Span) else source
        t = target.id if isinstance(target, Span) else target
        await self.bus.emit(self.run_id, "edge", {"edge": {"source": s, "target": t, "kind": kind, "label": label}})

    async def run_status(self, status: str, **data: Any) -> None:
        await self.bus.emit(self.run_id, "run", {"status": status, "data": data})
