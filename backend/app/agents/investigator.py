"""Defect Investigation Agent: analyses failures, gathers evidence, classifies defects.

For every failed scenario (and every broken link found by discovery):
  1. deterministic evidence capture through MCP: reload the page, read browser console errors and
     failed network requests (Playwright MCP);
  2. optional source-code investigation: when the GitHub MCP server is configured, the LLM picks
     GitHub tools (search_code / get_file_contents) to locate the code behind the failure; every
     call is pinned to the authorised repository by the gateway;
  3. a structured root-cause hypothesis from the LLM (Investigation schema);
  4. a deterministic classification the LLM cannot override:
       confirmed  - machine-checkable evidence: an expected value stated by the user or a requirement is
                    absent after all steps ran, or an HTTP error page
       suspected  - the expected value was invented by the planner, or the failure rests on the AI
                    judge's reading of the page only.
"""
from __future__ import annotations

import json
import re
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from app.agents import prompts
from app.agents.context import RunContext
from app.agents.runtime import structured_call, tool_loop
from app.agents.schemas import Investigation
from app.agents.state import QAState, agent_node
from app.core.events import Span
from app.core.security import wrap_untrusted

MAX_INVESTIGATIONS = 3
_HTTP_ERR = re.compile(r"\b(?:status\s*)?([45]\d\d)\b")
_CONFIDENCE = ["low", "medium", "high"]


_MONEY = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)")


def _amounts(text: str) -> set[float]:
    return {float(x.replace(",", "")) for x in _MONEY.findall(text or "")}


def anchored(value: str, trusted: str) -> bool:
    """Is an expected value stated by a trusted source (the user's instructions or a requirement)?

    Money compares by amount ("$41.5" == "Total: $41.50"); other values ("Items: 2") must appear as written.
    """
    m = _MONEY.search(value)
    if m:
        return float(m.group(1).replace(",", "")) in _amounts(trusted)
    squash = lambda t: re.sub(r"\s+", "", t or "").lower()  # noqa: E731
    return bool(squash(value)) and squash(value) in squash(trusted)


def classify(result: dict[str, Any], trusted: str = "") -> tuple[str, str]:
    """Deterministic defect classification (never decided by the LLM).

    confirmed: an expected value that a *trusted source* states (user instructions, retrieved requirements)
               is not on the page after every step ran.
    suspected: the page differs only from an expected value the AI planner wrote itself (it may be wrong,
               e.g. a miscalculated total), or the failure rests on the AI judge's reading alone.
    """
    missing = result.get("expected_missing") or []
    if not missing:
        return "suspected", ("Based on the AI judge's reading of the final page only; no machine-checkable "
                             "expected value confirmed the mismatch. Needs human review.")
    sourced = [v for v in missing if anchored(v, trusted)]
    if sourced:
        return "confirmed", (f"Deterministic assertion: expected {sourced} (stated in the instructions or "
                             "requirements) is not shown on the page after every step was performed.")
    return "suspected", (f"The page does not show the expected {missing}, but that value was written by the AI "
                         "planner and is not stated in the instructions or requirements, so the expectation "
                         "itself may be wrong. Needs human review.")


def trusted_text(state: QAState) -> str:
    """Sources an expected value may come from to count as confirmed evidence."""
    rag = state.get("rag") or {}
    return " ".join([state.get("instructions") or "", *rag.get("anchor_values", [])])


def console_errors(raw: str) -> list[str]:
    return [ln.strip()[:240] for ln in raw.splitlines() if re.search(r"\[(error|warning)\]|error", ln, re.I)][:8]


def failed_requests(raw: str) -> list[str]:
    out = []
    for ln in raw.splitlines():
        m = _HTTP_ERR.search(ln)
        if (m and "http" in ln.lower()) or "FAILED" in ln:
            out.append(ln.strip()[:240])
    return out[:8]


def code_refs(outcomes: list[tuple[dict, Any]]) -> list[str]:
    """File paths that GitHub tool results actually returned (so the report cites only real files)."""
    paths: list[str] = []
    for tc, o in outcomes:
        if tc["name"] in ("search_code", "get_file_contents") and o.ok:
            paths += re.findall(r'"path"\s*:\s*"([^"]+)"', o.raw_text)
    return list(dict.fromkeys(paths))[:6]


def cap_confidence(confidence: str, classification: str, has_code: bool) -> str:
    """Guardrail: a suspected defect or a hypothesis without source access can't be 'high' confidence."""
    level = _CONFIDENCE.index(confidence) if confidence in _CONFIDENCE else 0
    if classification == "suspected" or not has_code:
        level = min(level, 1)
    return _CONFIDENCE[level]


async def _diagnostics(ctx: RunContext, url: str, parent: Span) -> dict[str, list[str]]:
    """Reload the page and collect console errors + failed requests (deterministic MCP calls)."""
    gw = ctx.gateway
    out: dict[str, list[str]] = {"console_errors": [], "failed_requests": []}
    if not gw.has_tool("investigator", "browser_navigate"):
        return out
    await gw.invoke("investigator", "browser_navigate", {"url": url}, parent, origin="agent")
    if gw.has_tool("investigator", "browser_console_messages"):
        o = await gw.invoke("investigator", "browser_console_messages", {}, parent, origin="agent")
        out["console_errors"] = console_errors(o.raw_text) if o.ok else []
    if gw.has_tool("investigator", "browser_network_requests"):
        o = await gw.invoke("investigator", "browser_network_requests", {}, parent, origin="agent")
        out["failed_requests"] = failed_requests(o.raw_text) if o.ok else []
    return out


async def investigate_failure(ctx: RunContext, r: dict[str, Any], span: Span, github: bool,
                             trusted: str = "") -> dict[str, Any]:
    task = await ctx.tracer.start("task", f"Investigate {r['id']} · {r['title'][:40]}", span, agent="investigator",
                                  scenario={k: r.get(k) for k in ("id", "title", "expected_result", "actual_result")})
    classification, why = classify(r, trusted)
    diag = await _diagnostics(ctx, r["page_url"], task)
    facts = {
        "scenario": r["title"], "page": r["page_url"], "steps": r["steps"],
        "expected": r["expected_result"], "actual": r.get("actual_result"),
        "expected_values_missing_from_page": r.get("expected_missing"),
        "page_text_after_steps": r.get("final_page_text", [])[:20],
        "console_errors": diag["console_errors"], "failed_network_requests": diag["failed_requests"],
    }
    refs: list[str] = []
    code_notes = ""
    if github:  # LLM-selected GitHub tools, pinned to the authorised repo by the gateway
        loop = await tool_loop(ctx, agent="investigator", parent=task, system=prompts.INVESTIGATOR_CODE,
                               user=f"Failure to investigate:\n{wrap_untrusted(json.dumps(facts), 'test evidence')}")
        refs = code_refs(loop.outcomes)
        code_notes = loop.final_text[:1500]
    analysis = await structured_call(ctx, Investigation, [
        SystemMessage(prompts.INVESTIGATOR),
        HumanMessage(f"Evidence:\n{wrap_untrusted(json.dumps(facts), 'test evidence')}\n"
                     f"Source files inspected: {refs or 'none (no repository access)'}\n"
                     f"Code investigation notes: {code_notes or 'n/a'}"),
    ], parent=task, agent="investigator", label=f"Root-cause analysis {r['id']}")
    if analysis is None:
        analysis = Investigation(root_cause_hypothesis="Unknown: the analysis could not be produced.",
                                 affected_area=r["title"], suggested_fix="Reproduce manually and inspect the code.",
                                 confidence="low")
    confidence = cap_confidence(analysis.confidence, classification, bool(refs))
    evidence = [f"Expected: {r['expected_result']}", f"Actual: {r.get('actual_result')}"]
    if r.get("expected_missing"):
        evidence.append(f"Not on page after steps: {r['expected_missing']}")
    evidence += [f"Console: {c}" for c in diag["console_errors"][:3]]
    evidence += [f"Network: {f}" for f in diag["failed_requests"][:3]]
    if r.get("screenshot"):
        evidence.append(f"Screenshot: {r['screenshot']}")
    inv = {
        "id": r["id"], "kind": "functional", "title": r["title"], "page_url": r["page_url"],
        "steps": r["steps"], "expected_result": r["expected_result"], "actual_result": r.get("actual_result"),
        "classification": classification, "classification_reason": why,
        "root_cause_hypothesis": analysis.root_cause_hypothesis, "affected_area": analysis.affected_area,
        "suggested_fix": analysis.suggested_fix, "confidence": confidence,
        "confidence_capped": confidence != analysis.confidence, "code_refs": refs,
        "evidence": evidence, "screenshot": r.get("screenshot"), **diag,
    }
    g = await ctx.tracer.start("guardrail", f"Classification {r['id']}: {classification}", task, agent="investigator",
                               check="classification is deterministic; confidence capped without hard evidence",
                               classification=classification, reason=why, llm_confidence=analysis.confidence,
                               final_confidence=confidence)
    await g.end()
    await task.end("completed", investigation=inv, output=f"{classification}: {analysis.root_cause_hypothesis}")
    return inv


def broken_link_investigation(b: dict[str, Any], n: int) -> dict[str, Any]:
    """A 404 page is machine-checkable evidence: confirmed without an LLM call."""
    return {
        "id": f"BL-{n}", "kind": "broken_link", "title": f"Broken link: {b['url']}", "page_url": b["url"],
        "steps": [f"Open {src}" for src in b.get("linked_from", [])[:2]] + [f"Follow the link to {b['url']}"],
        "expected_result": "The linked page loads", "actual_result": b.get("note", "error page"),
        "classification": "confirmed", "classification_reason": "The linked URL returned an error page (HTTP 404).",
        "root_cause_hypothesis": "The page is linked from the site navigation but does not exist on the server.",
        "affected_area": "Navigation / site links", "suggested_fix": "Add the missing page or remove/fix the link.",
        "confidence": "high", "code_refs": [], "evidence": [f"Linked from: {', '.join(b.get('linked_from', []))}",
                                                              f"Result: {b.get('note')}"],
        "console_errors": [], "failed_requests": [],
    }


def needs_investigation(state: QAState) -> bool:
    failed = [r for r in state.get("results") or [] if r["status"] == "failed"]
    broken = (state.get("discovery") or {}).get("broken_links") or []
    return bool(failed or broken) and state.get("investigations") is None


@agent_node("investigator",
            task=lambda s: f"Investigate {sum(r['status'] == 'failed' for r in s.get('results') or [])} failed "
                           f"scenario(s) and {len((s.get('discovery') or {}).get('broken_links') or [])} broken link(s)",
            inputs=lambda s: {"executor_output": "failed results", "discovery_output": "broken links"})
async def investigator_node(state: QAState, ctx: RunContext, span: Span) -> tuple[dict, dict]:
    github = ctx.gateway.has_tool("investigator", "search_code")
    await span.update(code_access="GitHub MCP (" + (ctx.settings.github_repo or "") + ")" if github
                      else "none: GitHub MCP not configured (browser evidence only)")
    failed = [r for r in state.get("results") or [] if r["status"] == "failed"][:MAX_INVESTIGATIONS]
    out: list[dict[str, Any]] = []
    for r in failed:
        out.append(await investigate_failure(ctx, r, span, github, trusted_text(state)))
    for n, b in enumerate((state.get("discovery") or {}).get("broken_links") or [], 1):
        out.append(broken_link_investigation(b, n))
    summary = {c: sum(i["classification"] == c for i in out) for c in ("confirmed", "suspected")}
    return {"investigations": out}, {"investigated": len(out), **summary,
                                     "items": [{k: i[k] for k in ("id", "classification", "root_cause_hypothesis")}
                                               for i in out]}
