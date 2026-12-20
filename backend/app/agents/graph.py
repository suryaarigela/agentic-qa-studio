"""LangGraph workflow: supervisor hub with conditional routing to specialists.

    START -> supervisor -(conditional)-> discovery | planner | executor | investigator | reporter
                                         -> supervisor
                       -(issue drafts)-> request_approval -> publish_issues [interrupt: human] -> supervisor
                       -> END (finish)
"""
from __future__ import annotations

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from app.agents.approval import publish_issues_node, request_approval_node
from app.agents.context import RunContext
from app.agents.discovery import discovery_node
from app.agents.executor import executor_node
from app.agents.investigator import investigator_node
from app.agents.planner import planner_node
from app.agents.reporter import reporter_node
from app.agents.state import QAState
from app.agents.supervisor import FINISH, supervisor_node

SPECIALISTS = {
    "discovery": discovery_node,
    "planner": planner_node,
    "executor": executor_node,
    "investigator": investigator_node,
    "reporter": reporter_node,
}


def route(state: QAState) -> str:
    nxt = state.get("next_agent")
    return END if nxt in (None, FINISH) else nxt


def build_graph(checkpointer=None):
    g = StateGraph(QAState, context_schema=RunContext)
    g.add_node("supervisor", supervisor_node)
    for name, fn in SPECIALISTS.items():
        g.add_node(name, fn)
        g.add_edge(name, "supervisor")
    # Human-in-the-loop gate for external writes (see approval.py).
    g.add_node("request_approval", request_approval_node)
    g.add_node("publish_issues", publish_issues_node)
    g.add_edge("request_approval", "publish_issues")
    g.add_edge("publish_issues", "supervisor")
    g.add_edge(START, "supervisor")
    g.add_conditional_edges("supervisor", route,
                            {**{n: n for n in SPECIALISTS}, "request_approval": "request_approval", END: END})
    return g.compile(checkpointer=checkpointer or InMemorySaver())
