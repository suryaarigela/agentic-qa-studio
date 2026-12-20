"""Supervisor: interprets the request, routes between specialists, terminates.

Routing is *LLM-decided within policy bounds*: deterministic rules compute the
set of valid transitions from the shared state (e.g. you cannot execute before a
plan exists); when more than one is valid the LLM chooses, and an invalid choice
is overridden by the policy. Every decision is drawn as a routing node.
"""
from __future__ import annotations

import json
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.runtime import Runtime

from app.agents import prompts
from app.agents.context import RunContext
from app.agents.runtime import structured_call
from app.agents.schemas import MissionBrief, RouteDecision
from app.agents.approval import needs_review
from app.agents.investigator import needs_investigation
from app.agents.state import QAState

FINISH = "finish"
MAX_ATTEMPTS = 2


def allowed_next(state: QAState, max_steps: int, require_review: bool = True) -> tuple[list[str], str]:
    """Valid transitions given the current state (the deterministic routing policy)."""
    att = state.get("attempts", {})
    if state.get("report"):
        if needs_review(state, require_review):
            n = len(state["report"]["issue_drafts"])
            return ["request_approval"], f"{n} issue draft(s) need human approval before any external write"
        return [FINISH], "report delivered"
    if state.get("budget_exhausted"):
        return ["reporter"], "execution budget exhausted: produce partial report"
    if state.get("step", 0) >= max_steps:
        return ["reporter"], "supervisor step limit reached"
    if att.get("reporter", 0) >= MAX_ATTEMPTS:
        return [FINISH], "reporter failed repeatedly"
    for key, agent in (("discovery", "discovery"), ("plan", "planner")):
        if not state.get(key):
            n = att.get(agent, 0)
            if n == 0:
                return [agent], f"{agent} has not run yet"
            if n < MAX_ATTEMPTS:
                return [agent, "reporter"], f"{agent} failed once: retry or report"
            return ["reporter"], f"{agent} failed {n} times"
    results = state.get("results")
    if results is None:
        n = att.get("executor", 0)
        if n < MAX_ATTEMPTS:
            return ["executor"] if n == 0 else ["executor", "reporter"], "plan ready, not executed"
        return ["reporter"], "executor failed repeatedly"
    blocked = [r for r in results if r["status"] == "blocked"]
    if blocked and att.get("executor", 0) < MAX_ATTEMPTS:
        return ["executor", "reporter"], f"{len(blocked)} scenario(s) blocked: retry them or report"
    if needs_investigation(state) and att.get("investigator", 0) < MAX_ATTEMPTS:
        failed = sum(r["status"] == "failed" for r in results)
        broken = len((state.get("discovery") or {}).get("broken_links") or [])
        return ["investigator", "reporter"], (f"{failed} failed scenario(s) and {broken} broken link(s) "
                                              "not investigated yet")
    return ["reporter"], "all scenarios executed"


def _state_summary(state: QAState) -> dict[str, Any]:
    results = state.get("results") or []
    return {
        "discovery_done": bool(state.get("discovery")),
        "plan_scenarios": len((state.get("plan") or {}).get("scenarios", [])),
        "results": {s: sum(r["status"] == s for r in results) for s in ("passed", "failed", "blocked")},
        "broken_links": len((state.get("discovery") or {}).get("broken_links") or []),
        "investigated": state.get("investigations") is not None,
        "errors": [e["error"][:200] for e in state.get("errors", [])][-3:],
        "attempts": state.get("attempts", {}),
    }


async def supervisor_node(state: QAState, runtime: Runtime[RunContext]) -> dict[str, Any]:
    ctx = runtime.context
    t = ctx.tracer
    nodes = state.get("nodes", {})
    update: dict[str, Any] = {"nodes": {}}

    sup_id = nodes.get("supervisor")
    if not sup_id:  # first visit: understand the request
        sup = await t.start("supervisor", "Supervisor Agent", ctx.request_node, agent="supervisor",
                            task="Understand the request, delegate to specialists, coordinate and terminate",
                            mode=state["mode"])
        sup_id = sup.id
        update["nodes"]["supervisor"] = sup_id
        await t.edge(ctx.request_node, sup_id, "delegation", "user request")
        brief = await structured_call(ctx, MissionBrief, [
            SystemMessage(prompts.SUPERVISOR_BRIEF),
            HumanMessage(f"Website: {state['url']}\nTesting mode: {state['mode']}\n"
                         f"User instructions: {state['instructions'] or '(none: explore and test key features)'}"),
        ], parent=sup_id, agent="supervisor", label="Interpret request")
        if brief is None:
            brief = MissionBrief(objective=f"Test the key functionality of {state['url']}",
                                 focus_areas=[], constraints=[])
        update["brief"] = brief.model_dump()

    candidates, why = allowed_next(state, ctx.settings.max_supervisor_steps, ctx.settings.require_defect_review)
    decided_by, chosen, reason = "policy", candidates[0], why
    if len(candidates) > 1:
        decision = await structured_call(ctx, RouteDecision, [
            SystemMessage(prompts.SUPERVISOR_ROUTE),
            HumanMessage(f"Allowed next agents: {candidates}\nSituation: {why}\n"
                         f"State: {json.dumps(_state_summary(state))}"),
        ], parent=sup_id, agent="supervisor", label="Routing decision")
        if decision and decision.next_agent in candidates:
            decided_by, chosen, reason = "llm", decision.next_agent, decision.reason
        else:
            decided_by, reason = "policy-override", f"LLM choice invalid/unavailable; {why}"

    route = await t.start("routing", f"Route → {chosen}", sup_id, agent="supervisor",
                          candidates=candidates, chosen=chosen, reason=reason, decided_by=decided_by,
                          step=state.get("step", 0) + 1)
    await route.end()
    if chosen == FINISH:
        await t.finish(sup_id, "completed", final_decision=reason)
    update["nodes"]["last_route"] = route.id
    update["next_agent"] = chosen
    update["step"] = state.get("step", 0) + 1
    return update
