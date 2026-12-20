"""Human-in-the-loop approval gate for external writes (GitHub issues).

Two LangGraph nodes, because a node that calls `interrupt()` is re-executed from its start on resume:
  request_approval  - records the approval checkpoint (amber node on the dashboard) once;
  publish_issues    - calls `interrupt()` FIRST, so nothing before it repeats. The run pauses (state is
                      checkpointed by LangGraph), the dashboard shows the drafts, a person approves or
                      rejects each one, the run resumes with `Command(resume=decision)`, and only the
                      approved drafts are filed through the GitHub MCP server.
The decision is also a human triage of the AI-found defects, so it is recorded in the report even
when GitHub is not configured (nothing external is written then).
"""
from __future__ import annotations

import json
import re
from typing import Any

from langgraph.runtime import Runtime
from langgraph.types import interrupt

from app.agents.context import RunContext
from app.agents.reporter import build_markdown, export_files, issues_markdown
from app.agents.state import QAState


def needs_review(state: QAState, require_review: bool) -> bool:
    return bool(require_review and (state.get("report") or {}).get("issue_drafts") and not state.get("issue_review"))


async def request_approval_node(state: QAState, runtime: Runtime[RunContext]) -> dict[str, Any]:
    ctx = runtime.context
    drafts = state["report"]["issue_drafts"]
    github = ctx.gateway.has_tool("reporter", "issue_write")
    span = await ctx.tracer.start(
        "approval", f"Human approval · {len(drafts)} issue draft(s)", state.get("nodes", {}).get("last_route"),
        agent="reporter", status="awaiting_approval",
        question="Which AI-found defects are real and should be filed as GitHub issues?",
        drafts=[{k: d[k] for k in ("draft_id", "source_id", "title", "classification", "labels", "body")} for d in drafts],
        github=github, repo=ctx.settings.github_repo if github else None,
        action="github:issue_write (method=create)" if github else "none (GitHub MCP not configured: triage only)",
        timeout_s=ctx.settings.approval_timeout_s)
    if out := state.get("nodes", {}).get("reporter_output"):
        await ctx.tracer.edge(out, span.id, "handoff", "issue drafts")
    return {"nodes": {"approval": span.id}}


def _issue_url(raw: str) -> tuple[str | None, int | None]:
    url = re.search(r'"html_url"\s*:\s*"(https://github\.com/[^"]+/issues/\d+)"', raw) or \
        re.search(r"(https://github\.com/\S+/issues/\d+)", raw)
    num = re.search(r'"number"\s*:\s*(\d+)', raw)
    return (url.group(1) if url else None), (int(num.group(1)) if num else None)


async def publish_issues_node(state: QAState, runtime: Runtime[RunContext]) -> dict[str, Any]:
    report = dict(state["report"])
    drafts = report["issue_drafts"]
    # Pause here. Everything below runs only after a human decision (or the approval timeout).
    decision: dict[str, Any] = interrupt({"approval_node": state["nodes"]["approval"],
                                          "drafts": [{k: d[k] for k in ("draft_id", "title", "classification")}
                                                     for d in drafts]})
    ctx = runtime.context
    t = ctx.tracer
    ids = {d["draft_id"] for d in drafts}
    approved = [i for i in decision.get("approved", []) if i in ids]
    timed_out = bool(decision.get("timed_out"))
    rejected = sorted(ids - set(approved))
    await t.finish(state["nodes"]["approval"], "skipped" if timed_out else "completed",
                   decision="timed out: nothing approved" if timed_out else "decided",
                   approved=approved, rejected=rejected, reviewer=None if timed_out else decision.get("reviewer", "dashboard user"),
                   comment=decision.get("comment", ""))

    github = ctx.gateway.has_tool("reporter", "issue_write")
    pub = await t.start("agent", "Reporting Agent · publish issues", state["nodes"]["approval"], agent="reporter",
                        task=f"File {len(approved)} approved issue(s) in {ctx.settings.github_repo}" if github
                        else "Record the human triage (GitHub MCP not configured)")
    not_filed = "not reviewed (approval timed out)" if timed_out else "rejected by reviewer"
    status: dict[str, str] = {d: not_filed for d in rejected}
    issues: list[dict[str, Any]] = []
    for d in drafts:
        if d["draft_id"] not in approved:
            issues.append({"draft_id": d["draft_id"], "source_id": d["source_id"],
                           "status": "timed out" if timed_out else "rejected", "url": None})
            continue
        entry = {"draft_id": d["draft_id"], "source_id": d["source_id"], "status": "approved", "url": None}
        if not github:
            entry["status"] = "approved (not filed: GitHub MCP not configured)"
        else:
            dup = None
            if ctx.gateway.has_tool("reporter", "search_issues"):  # avoid filing the same defect twice
                q = f'"{d["title"][5:60]}" in:title is:issue is:open'
                o = await ctx.gateway.invoke("reporter", "search_issues", {"query": q}, pub, origin="agent")
                dup = _issue_url(o.raw_text)[0] if o.ok else None
            if dup:
                entry.update(status="duplicate of an open issue", url=dup)
            else:
                o = await ctx.gateway.invoke(
                    "reporter", "issue_write",
                    {"method": "create", "title": d["title"], "body": d["body"], "labels": d["labels"]},
                    pub, origin="agent", approved=True)
                url, number = _issue_url(o.raw_text)
                entry.update(status="created" if o.ok else f"error: {o.raw_text[:200]}", url=url, number=number)
        status[d["draft_id"]] = entry["status"]
        issues.append(entry)

    triage = {d["source_id"]: ("accepted by reviewer" if d["draft_id"] in approved else "dismissed by reviewer")
              for d in drafts} if not timed_out else {}
    report["investigations"] = [{**i, "triage": triage.get(i["id"], "not reviewed")}
                                for i in report.get("investigations", [])]
    report["issues"] = issues
    report["issue_review"] = {"approved": approved, "rejected": rejected, "timed_out": timed_out,
                              "reviewer": None if timed_out else decision.get("reviewer", "dashboard user"), "status": status}
    export = await export_files(ctx, {"report.md": build_markdown(report),
                                      "report.json": json.dumps(report, indent=2, default=str),
                                      "issues.md": issues_markdown(drafts, report["issue_review"])}, pub)
    report["files"], report["exported_via"] = export["files"], export["via"]
    created = sum(i["status"] == "created" for i in issues)
    await pub.end("completed", output={"approved": len(approved), "rejected": len(rejected), "created": created,
                                       "issues": issues})
    return {"report": report, "issue_review": report["issue_review"], "nodes": {"publisher": pub.id}}
