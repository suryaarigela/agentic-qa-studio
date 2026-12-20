"""Phase 2: investigation, human approval gate, Filesystem/GitHub MCP guards."""
import operator
from pathlib import Path
from typing import Annotated, TypedDict

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from app.agents.investigator import (anchored, broken_link_investigation, cap_confidence, classify,
                                     needs_investigation, trusted_text)
from app.agents.reporter import issue_drafts
from app.agents.supervisor import FINISH, allowed_next
from app.config import Settings
from app.core.events import Tracer
from app.core.harness import RunBudget, RunControl
from app.core.security import SecurityError
from app.mcp.gateway import ToolGateway, ToolPolicy

FAILED = {"id": "TC-1", "title": "Cart total", "status": "failed", "page_url": "http://127.0.0.1:8090/p.html",
          "steps": ["Click 'Add'"], "expected_result": "Total: $105.00", "actual_result": "Total: $50.00",
          "expected_missing": ["$105.00"]}
BASE = {"discovery": {"broken_links": []}, "plan": {"scenarios": [FAILED]}, "attempts": {"executor": 1}}


def test_routing_investigates_failures_then_requires_approval():
    state = {**BASE, "results": [FAILED]}
    assert allowed_next(state, 12)[0] == ["investigator", "reporter"]
    state["investigations"] = [{"id": "TC-1"}]
    assert allowed_next(state, 12)[0] == ["reporter"]
    state["report"] = {"issue_drafts": [{"draft_id": "ISSUE-1"}]}
    assert allowed_next(state, 12)[0] == ["request_approval"]
    assert allowed_next(state, 12, require_review=False)[0] == [FINISH]
    state["issue_review"] = {"approved": []}
    assert allowed_next(state, 12)[0] == [FINISH]


def test_no_investigation_when_everything_passed():
    state = {**BASE, "results": [{**FAILED, "status": "passed"}]}
    assert not needs_investigation(state)
    assert allowed_next(state, 12)[0] == ["reporter"]


def test_classification_is_deterministic():
    # The expected value must come from a trusted source to count as confirmed evidence.
    assert classify(FAILED, "Add both products; the cart must show Total: $105.00")[0] == "confirmed"
    assert classify(FAILED)[0] == "suspected"                       # planner-invented expectation
    assert classify({**FAILED, "expected_missing": []}, "$105.00")[0] == "suspected"
    assert cap_confidence("high", "suspected", has_code=True) == "medium"   # LLM can't over-claim
    assert cap_confidence("high", "confirmed", has_code=False) == "medium"
    assert cap_confidence("high", "confirmed", has_code=True) == "high"
    bl = broken_link_investigation({"url": "http://x/about.html", "linked_from": ["Home"], "note": "404"}, 1)
    assert bl["classification"] == "confirmed" and bl["id"] == "BL-1"


def test_issue_drafts_are_sanitised():
    inv = {"id": "TC-1", "title": "Total <script>", "classification": "confirmed", "classification_reason": "x",
           "steps": ["ping @octocat"], "expected_result": "a", "confidence": "high",
           "actual_result": "token ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789", "evidence": [],
           "root_cause_hypothesis": "r", "suggested_fix": "f", "code_refs": []}
    d = issue_drafts([inv], "http://127.0.0.1:8090/", "run-1")[0]
    assert "@octocat" not in d["body"]                  # no unintended GitHub mentions
    assert "<script>" not in d["title"] + d["body"]
    assert "ghp_" not in d["body"]                      # secrets redacted
    assert d["labels"] == ["bug", "agentic-qa", "confirmed"]


def _gateway(tmp_path: Path, repo: str | None = "acme/shop") -> ToolGateway:
    s = Settings(data_dir=tmp_path, github_repo=repo)
    return ToolGateway(run_id="run-x", conns={}, policy=ToolPolicy({}), tracer=None,  # type: ignore[arg-type]
                       control=RunControl(RunBudget(1, 1, 60)), settings=s)


def test_filesystem_writes_confined_to_run_folder(tmp_path):
    gw = _gateway(tmp_path)
    ok = str(gw.artifact_dir / "report.md")
    assert gw._guard_args("filesystem", "write_file", {"path": ok, "content": "x"})["path"] == ok
    for bad in ("/etc/passwd", str(gw.artifact_dir / ".." / "other-run" / "x.md"), "../../x"):
        with pytest.raises(SecurityError):
            gw._guard_args("filesystem", "write_file", {"path": bad, "content": "x"})


def test_github_calls_pinned_to_authorised_repo(tmp_path):
    gw = _gateway(tmp_path)
    a = gw._guard_args("github", "search_code", {"query": "cart total"})
    assert a["query"].endswith("repo:acme/shop")
    with pytest.raises(SecurityError):
        gw._guard_args("github", "search_code", {"query": "password repo:evil/secrets"})
    with pytest.raises(SecurityError):
        gw._guard_args("github", "get_file_contents", {"owner": "evil", "repo": "shop", "path": "x"})
    assert gw._guard_args("github", "get_file_contents", {"path": "a.js"})["owner"] == "acme"
    with pytest.raises(PermissionError):  # issues may be created, never edited/closed
        gw._guard_args("github", "issue_write", {"method": "update", "issue_number": 1})
    with pytest.raises(PermissionError):
        _gateway(tmp_path, repo=None)._guard_args("github", "search_code", {"query": "x"})


def test_external_writes_need_approval():
    policy = ToolPolicy({"approval_required": ["github:issue_write"]})
    assert policy.needs_approval("github", "issue_write")
    assert not policy.needs_approval("github", "search_code")


class _S(TypedDict, total=False):
    log: Annotated[list[str], operator.add]
    decision: dict


async def test_langgraph_interrupt_pauses_and_resumes():
    """The run loop relies on: ainvoke returns '__interrupt__' and Command(resume=...) continues."""
    calls = []

    async def gate(state: _S):
        calls.append("gate")                      # re-executed on resume: must have no side effects before
        decision = interrupt({"drafts": ["ISSUE-1"]})
        return {"decision": decision, "log": ["published"]}

    g = StateGraph(_S)
    g.add_node("gate", gate)
    g.add_edge(START, "gate")
    g.add_edge("gate", END)
    app = g.compile(checkpointer=InMemorySaver())
    cfg = {"configurable": {"thread_id": "t1"}}
    out = await app.ainvoke({"log": []}, cfg)
    assert out["__interrupt__"][0].value == {"drafts": ["ISSUE-1"]}
    out = await app.ainvoke(Command(resume={"approved": ["ISSUE-1"]}), cfg)
    assert out["decision"] == {"approved": ["ISSUE-1"]} and out["log"] == ["published"]
    assert calls == ["gate", "gate"]


def test_expected_values_are_anchored_to_trusted_sources():
    assert anchored("Total: $41.50", "2 adults + 1 child give \"Total: $41.50\"")
    assert anchored("$41.5", "Total: $41.50")                          # money compares by amount
    assert anchored("$1,200.00", "a limit of $1200")
    assert not anchored("$55.00", "Total: $105.00")
    assert anchored("Items: 2", "the badge shows Items: 2")
    assert not anchored("Items: 2", "type 2 into Adult tickets")       # a bare number is not enough
    state = {"instructions": "verify the total", "rag": {"anchor_values": ["Total: $41.50"]}}
    assert classify({**FAILED, "expected_missing": ["Total: $41.50"]}, trusted_text(state))[0] == "confirmed"
    assert classify(FAILED, trusted_text(state))[0] == "suspected"
