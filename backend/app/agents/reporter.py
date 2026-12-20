"""Reporting Agent: consolidates agent outputs into a JSON + Markdown report."""
from __future__ import annotations

import json
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from app.agents import prompts
from app.agents.context import RunContext
from app.agents.runtime import call_llm
from app.agents.state import QAState, agent_node
from app.core.events import Span
from app.core.harness import BudgetExceeded
from app.core.security import redact
from app.rag.traceability import build_traceability

MAX_DRAFTS = 6


def _safe(text: Any, limit: int = 400) -> str:
    """Website-derived text going into a GitHub issue: redact secrets, neutralise @mentions and
    markdown/HTML injection, bound the length."""
    t = str(redact(str(text or "")))[:limit]
    t = t.replace("@", "@\u200b").replace("<", "&lt;").replace("`", "'")
    return t.replace("\n", " ").strip()


def issue_drafts(investigations: list[dict[str, Any]], url: str, run_id: str,
                 requirements: dict[str, list[dict[str, Any]]] | None = None) -> list[dict[str, Any]]:
    """One GitHub issue draft per investigated defect. Nothing is filed without human approval.

    requirements: scenario id -> the business requirements it verifies (requirements mode).
    """
    drafts = []
    for n, inv in enumerate(investigations[:MAX_DRAFTS], 1):
        reqs = (requirements or {}).get(inv["id"], [])
        steps = "\n".join(f"{i}. {_safe(st, 200)}" for i, st in enumerate(inv.get("steps", []), 1))
        evidence = "\n".join(f"- {_safe(e, 300)}" for e in inv.get("evidence", []))
        body = "\n".join([
            f"**Found by:** Agentic QA Studio run `{run_id}` on {_safe(url, 200)}",
            f"**Classification:** {inv['classification']} ({_safe(inv['classification_reason'], 300)})",
            f"**Confidence:** {inv.get('confidence', 'low')}", "",
            *(["### Violated requirement" + ("s" if len(reqs) > 1 else ""),
               *[f"- **{_safe(r['req_id'], 40)}** ({_safe(r['source'], 120)}): {_safe(r['text'], 400)}" for r in reqs],
               ""] if reqs else []),
            "### Steps to reproduce", steps or "-", "",
            "### Expected", f"> {_safe(inv.get('expected_result'))}", "",
            "### Actual", f"> {_safe(inv.get('actual_result'))}", "",
            "### Evidence", evidence or "-", "",
            "### Likely root cause (AI hypothesis, verify before fixing)", _safe(inv.get("root_cause_hypothesis"), 600),
            "", f"**Suggested fix:** {_safe(inv.get('suggested_fix'), 400)}",
            *(["", "**Related files:** " + ", ".join(f"`{_safe(f, 120)}`" for f in inv["code_refs"])]
              if inv.get("code_refs") else []),
            "", "_Drafted by an AI testing agent and approved by a human reviewer._",
        ])
        drafts.append({
            "draft_id": f"ISSUE-{n}", "source_id": inv["id"], "classification": inv["classification"],
            "title": f"[QA] {_safe(inv['title'], 90)}",
            "labels": ["bug", "agentic-qa", "confirmed" if inv["classification"] == "confirmed" else "needs-triage"],
            "requirement_ids": [r["req_id"] for r in reqs],
            "body": body,
        })
    return drafts


async def export_files(ctx: RunContext, files: dict[str, str], parent: Span | str) -> dict[str, Any]:
    """Export report files through the Filesystem MCP server (falls back to a direct write so a
    report is never lost when the server is down or the tool budget is exhausted)."""
    run_dir = ctx.gateway.artifact_dir.resolve()
    exported, fallback = [], []
    for name, content in files.items():
        ok = False
        if ctx.gateway.has_tool("reporter", "write_file"):
            try:
                o = await ctx.gateway.invoke("reporter", "write_file", {"path": str(run_dir / name), "content": content},
                                             parent, origin="agent")
                ok = o.ok
            except BudgetExceeded:
                ok = False
        if not ok:
            (run_dir / name).write_text(content)
            fallback.append(name)
        exported.append(f"/api/artifacts/{ctx.run_id}/{name}")
    via = "Filesystem MCP" if not fallback else (
        "direct write (Filesystem MCP unavailable)" if len(fallback) == len(files)
        else f"Filesystem MCP (direct-write fallback for {fallback})")
    return {"files": exported, "via": via}


def issues_markdown(drafts: list[dict[str, Any]], review: dict[str, Any] | None = None) -> str:
    lines = ["# GitHub issue drafts", ""]
    for d in drafts:
        state = (review or {}).get("status", {}).get(d["draft_id"], "awaiting human review")
        lines += [f"## {d['draft_id']} · {d['title']}", "", f"*Labels:* {', '.join(d['labels'])} · *Status:* {state}",
                  "", d["body"], "", "---", ""]
    return "\n".join(lines)


def key_facts(report: dict[str, Any], trace: dict[str, Any] | None) -> str:
    """Counts computed from the data (never from the LLM)."""
    t = report["totals"]
    parts = [f"{t['passed']} passed, {t['failed']} failed, {t['blocked']} blocked of {t['total']} scenario(s)",
             f"{len(report['broken_links'])} broken link(s)", f"{len(report['findings'])} security finding(s)"]
    if trace:
        sm = trace["summary"]
        parts.append(f"requirements tested {sm['tested']}/{sm['requirements']}"
                     + (f" ({sm['failed']} violated)" if sm["failed"] else ""))
    return "Key facts: " + "; ".join(parts) + "."


def build_markdown(r: dict[str, Any]) -> str:
    lines = [f"# Test Report – {r['url']}", "", f"**Run:** `{r['run_id']}`  ", f"**Mode:** {r['mode']}", "",
             "## Summary", "", r["summary"], "", "## Results", "",
             f"Passed **{r['totals']['passed']}** · Failed **{r['totals']['failed']}** · "
             f"Blocked **{r['totals']['blocked']}** (of {r['totals']['total']})", "",
             "| ID | Scenario | Requirements | Priority | Status | Actual result |", "|---|---|---|---|---|---|"]
    for s in r["scenarios"]:
        actual = s.get("actual_result", "").replace("|", "\\|").replace("\n", " ")[:160]
        reqs = ", ".join(s.get("requirement_ids") or []) or "–"
        lines.append(f"| {s['id']} | {s['title']} | {reqs} | {s['priority']} | {s['status'].upper()} | {actual} |")
    if tr := r.get("traceability"):
        sm = tr["summary"]
        lines += ["", "## Requirements traceability", "",
                  f"Documents: {', '.join(r.get('requirements_documents') or [])}  ",
                  f"Coverage: **{sm['tested']}/{sm['requirements']}** requirements tested ({sm['coverage_pct']}%) · "
                  f"passed {sm['passed']} · failed {sm['failed']} · blocked {sm['blocked']}", "",
                  "| Requirement | Text | Source | Test cases | Status |", "|---|---|---|---|---|"]
        for row in tr["rows"]:
            text = str(row["text"]).replace("|", "\\|").replace("\n", " ")[:140]
            tests = ", ".join(t + ("≈" if t in row.get("auto_linked", []) else "") for t in row["tests"]) or "–"
            lines.append(f"| {row['req_id']} | {text} | {row['source']} | {tests} | "
                         f"{row['status'].upper()} |")
        if sm.get("auto_linked_tests"):
            lines += ["", "≈ linked automatically by embedding similarity (the planner did not cite a requirement)."]
        if sm["untraced_tests"]:
            lines += ["", f"Test cases not traced to a requirement: {', '.join(sm['untraced_tests'])}"]
    if r.get("investigations"):
        lines += ["", "## Defect investigation", "",
                  "| ID | Defect | Classification | Confidence | Likely root cause | Reviewer |", "|---|---|---|---|---|---|"]
        for i in r["investigations"]:
            cause = str(i.get("root_cause_hypothesis", "")).replace("|", "\\|").replace("\n", " ")[:200]
            lines.append(f"| {i['id']} | {i['title'][:70]} | {i['classification'].upper()} | {i.get('confidence')} | "
                         f"{cause} | {i.get('triage', 'pending')} |")
    elif r["defects"]:
        lines += ["", "## Potential defects", ""]
        for d in r["defects"]:
            lines.append(f"- **{d['id']} {d['title']}** – expected: {d['expected_result']}; actual: {d['actual_result']}")
    if r.get("issues"):
        lines += ["", "## GitHub issues", ""]
        lines += [f"- {i['draft_id']} ({i['source_id']}): **{i['status']}**" + (f" – {i['url']}" if i.get("url") else "")
                  for i in r["issues"]]
    elif r.get("issue_drafts"):
        lines += ["", f"## GitHub issue drafts", "", f"{len(r['issue_drafts'])} draft(s) in issues.md, awaiting human review."]
    if r.get("broken_links"):
        lines += ["", "## Broken links", ""]
        lines += [f"- {b['url']} (linked from {', '.join(b['linked_from'])}): {b['note']}" for b in r["broken_links"]]
    if r["findings"]:
        lines += ["", "## Security / guardrail findings", ""]
        lines += [f"- {f['type']} at {f['source']}: {', '.join(f['patterns'])}" for f in r["findings"]]
    if r["errors"]:
        lines += ["", "## Execution errors", ""] + [f"- {e['agent']}: {e['error']}" for e in r["errors"]]
    lines += ["", "## Usage", "", f"```json\n{json.dumps(r['usage'], indent=2)}\n```"]
    return "\n".join(lines)


@agent_node("reporter", task=lambda s: "Consolidate agent outputs and produce the test report",
            inputs=lambda s: {"executor_output": "test results", "discovery_output": "site summary"})
async def reporter_node(state: QAState, ctx: RunContext, span: Span) -> tuple[dict, dict]:
    results = state.get("results") or []
    totals = {s: sum(r["status"] == s for r in results) for s in ("passed", "failed", "blocked")}
    totals["total"] = len(results)
    defects = [r for r in results if r["status"] == "failed"]
    investigations = state.get("investigations") or []
    findings = {(f["type"], f["source"]): f for f in state.get("findings", [])}.values()
    rag = state.get("rag")
    trace = build_traceability(rag["catalog"], rag["refs"], results,
                               (state.get("plan") or {}).get("auto_links")) if rag else None
    req_text = {c["req_id"]: c for c in (rag or {}).get("catalog", [])}
    req_text.update({h["ref"]: {"req_id": h["ref"], "text": h["text"], "source": h["source"]}
                     for h in (rag or {}).get("retrieved", []) if h["ref"] not in req_text})
    by_scenario = {r["id"]: [{"req_id": rid, "text": req_text[rid]["text"],
                              "source": req_text[rid].get("source") or ", ".join(
                                  str(x) for x in (req_text[rid].get("document"), req_text[rid].get("section")) if x)}
                             for rid in r.get("requirement_ids") or [] if rid in req_text] for r in results}
    report: dict[str, Any] = {
        "run_id": ctx.run_id, "url": state["url"], "mode": state["mode"],
        "instructions": state["instructions"], "brief": state.get("brief"),
        "site_summary": (state.get("discovery") or {}).get("summary"),
        "totals": totals, "scenarios": results, "defects": defects, "findings": list(findings),
        "errors": state.get("errors", []), "screenshots": ctx.gateway.screenshots,
        "broken_links": (state.get("discovery") or {}).get("broken_links", []),
        "investigations": investigations,
        "issue_drafts": issue_drafts(investigations, state["url"], ctx.run_id, by_scenario),
    }
    if rag:
        report["traceability"] = trace
        report["requirements_documents"] = rag["documents"]
    digest = {k: report[k] for k in ("url", "totals", "site_summary", "errors")}
    digest["scenarios"] = [{"id": r["id"], "title": r["title"], "status": r["status"],
                            "actual": r["actual_result"][:200]} for r in results]
    digest["scenarios"] = [{**d, "expected": r["expected_result"]} for d, r in zip(digest["scenarios"], results)]
    if trace:
        for d, r in zip(digest["scenarios"], results):
            d["requirements"] = r.get("requirement_ids") or []
        digest["requirements_coverage"] = trace["summary"]
        digest["failed_requirements"] = [row["req_id"] for row in trace["rows"] if row["status"] == "failed"]
    digest["broken_links"] = report["broken_links"]
    digest["security_findings"] = [{"type": f["type"], "source": f["source"]} for f in report["findings"]]
    digest["investigations"] = [{k: i.get(k) for k in ("id", "classification", "root_cause_hypothesis")}
                                for i in investigations]
    if state.get("budget_exhausted"):
        summary = (f"Run stopped early (budget exhausted). {totals['passed']} passed, {totals['failed']} failed, "
                   f"{totals['blocked']} blocked of {totals['total']} scenarios.")
    else:
        msg, _ = await call_llm(ctx, [SystemMessage(prompts.REPORTER), HumanMessage(json.dumps(digest))],
                                parent=span, agent="reporter", label="Write executive summary")
        # Deterministic facts first: the narrative is AI-written and a small model can contradict the data.
        summary = f"{key_facts(report, trace)}\n\n{str(msg.content).strip()}"
    report["summary"] = summary
    report["usage"] = ctx.control.budget.snapshot()

    files = {"report.md": build_markdown(report), "report.json": json.dumps(report, indent=2, default=str)}
    if report["issue_drafts"]:
        files["issues.md"] = issues_markdown(report["issue_drafts"])
    export = await export_files(ctx, files, span)
    report["files"], report["exported_via"] = export["files"], export["via"]
    return {"report": report}, {"summary": summary, "totals": totals, "defects": len(defects),
                                **({"requirements_coverage": trace["summary"]} if trace else {}),
                                "issue_drafts": len(report["issue_drafts"]), "files": export["files"],
                                "exported_via": export["via"]}
