"""Shared LangGraph workflow state + the agent node wrapper."""
from __future__ import annotations

import operator
from typing import Annotated, Any, Awaitable, Callable, TypedDict

from langgraph.runtime import Runtime

from app.agents.context import RunContext
from app.core.events import Span
from app.core.harness import BudgetExceeded, RunCancelled


def _merge(a: dict | None, b: dict | None) -> dict:
    return {**(a or {}), **(b or {})}


class QAState(TypedDict, total=False):
    # request
    run_id: str
    url: str
    instructions: str
    mode: str
    document_ids: list[str]             # requirements documents selected for this run (RAG)
    # agent outputs (each agent writes only its own key -> context isolation)
    brief: dict[str, Any] | None
    discovery: dict[str, Any] | None
    plan: dict[str, Any] | None
    rag: dict[str, Any] | None           # retrieved requirements + catalog (written by the planner)
    results: list[dict[str, Any]] | None
    investigations: list[dict[str, Any]] | None
    report: dict[str, Any] | None
    issue_review: dict[str, Any] | None   # human decision on issue drafts (approval gate)
    # orchestration
    next_agent: str | None
    step: int
    attempts: Annotated[dict[str, int], _merge]
    errors: Annotated[list[dict[str, Any]], operator.add]
    findings: Annotated[list[dict[str, Any]], operator.add]
    budget_exhausted: bool
    # execution-graph node ids (so later nodes can link to earlier ones)
    nodes: Annotated[dict[str, str], _merge]


AgentFn = Callable[[QAState, RunContext, Span], Awaitable[tuple[dict[str, Any], dict[str, Any]]]]

AGENT_LABELS = {
    "discovery": "Website Discovery Agent",
    "planner": "Test Planning Agent",
    "executor": "Test Execution Agent",
    "investigator": "Defect Investigation Agent",
    "reporter": "Reporting Agent",
}


def agent_node(name: str, *, task: Callable[[QAState], str],
               inputs: Callable[[QAState], dict[str, str]] | None = None):
    """Wrap a specialist agent: trace it, isolate failures, link hand-offs.

    The wrapped function returns (state_update, output_for_dashboard).
    `inputs` maps upstream output-node keys to hand-off labels, drawn as edges.
    """
    def deco(fn: AgentFn):
        async def node(state: QAState, runtime: Runtime[RunContext]) -> dict[str, Any]:
            ctx = runtime.context
            nodes = state.get("nodes", {})
            attempts = {name: state.get("attempts", {}).get(name, 0) + 1}
            span = await ctx.tracer.start("agent", AGENT_LABELS[name], nodes.get("last_route"), agent=name,
                                          task=task(state), attempt=attempts[name])
            for key, label in (inputs(state) if inputs else {}).items():
                if nodes.get(key):
                    await ctx.tracer.edge(nodes[key], span, "handoff", label)
            try:
                update, output = await fn(state, ctx, span)
            except RunCancelled:
                await span.end("skipped", error="cancelled")
                raise
            except BudgetExceeded as exc:
                await span.fail(str(exc))
                return {"budget_exhausted": True, "attempts": attempts,
                        "errors": [{"agent": name, "error": str(exc), "kind": "budget"}]}
            except Exception as exc:  # noqa: BLE001 - failure isolation; supervisor decides recovery
                await span.fail(f"{type(exc).__name__}: {exc}")
                return {"attempts": attempts, "errors": [{"agent": name, "error": f"{type(exc).__name__}: {exc}"}]}
            out = await ctx.tracer.start("agent_output", f"{AGENT_LABELS[name].replace(' Agent', '')} output",
                                         span, agent=name, output=output)
            await out.end()
            await span.end("completed")
            update.setdefault("nodes", {})[f"{name}_output"] = out.id
            update["attempts"] = attempts
            return update
        # No functools.wraps: LangGraph inspects the signature to inject `runtime`.
        node.__name__ = f"{name}_node"
        return node
    return deco
