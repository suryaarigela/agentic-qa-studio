"""Website Discovery Agent: LLM-driven read-only exploration via Playwright MCP,
grounded by deterministic snapshot parsing."""
from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlsplit

from langchain_core.messages import HumanMessage, SystemMessage

from app.agents import prompts
from app.agents.context import RunContext
from app.agents.runtime import structured_call, tool_loop
from app.agents.schemas import DiscoverySummary, PageInfo
from app.agents.snapshot import page_meta, parse_snapshot
from app.agents.state import QAState, agent_node
from app.core.events import Span

MAX_PAGES = 6


def _origin(url: str) -> str:
    p = urlsplit(url)
    return f"{p.scheme}://{p.netloc}"


def compact_pages(pages: list[dict[str, Any]], max_links: int = 12) -> list[dict[str, Any]]:
    """Context selection: only what downstream agents need from each page."""
    return [{"url": p["url"], "title": p["title"], "headings": p["headings"][:5],
             "links": [f"{l['name']} -> {l['url']}" for l in p["links"][:max_links]],
             "buttons": p["buttons"][:10], "inputs": p["inputs"][:10], "texts": p.get("texts", [])[:12],
             **({"note": p["status_note"]} if p.get("status_note") else {})} for p in pages]


def _norm(u: str) -> str:
    """Canonical page key: no fragment/query/trailing slash; '/index.html' == '/'."""
    u = u.split("#")[0].split("?")[0]
    for suffix in ("/index.html", "/index.htm"):
        if u.endswith(suffix):
            u = u[: -len(suffix)]
    return u.rstrip("/")


def _crawl_candidates(pages: dict[str, PageInfo], origin: str, seen: list[str]) -> list[str]:
    """Same-origin links from observed pages that were not visited yet (no fragments/queries)."""
    known = {_norm(u) for u in [*seen, *pages]}
    out: list[str] = []
    for p in pages.values():
        for link in p.links:
            u = (link.url or "").split("#")[0].split("?")[0]
            if u.startswith(origin) and _norm(u) not in known:
                known.add(_norm(u))
                out.append(u)
    return out


@agent_node("discovery", task=lambda s: f"Discover pages, links, buttons and forms on {s['url']}")
async def discovery_node(state: QAState, ctx: RunContext, span: Span) -> tuple[dict, dict]:
    url, origin = state["url"], _origin(state["url"])
    brief = state.get("brief") or {}
    loop = await tool_loop(
        ctx, agent="discovery", parent=span,
        system=prompts.DISCOVERY.format(max_pages=3, origin=origin),
        user=f"Start URL: {url}\nFocus areas: {brief.get('focus_areas') or 'all main features'}")

    pages: dict[str, PageInfo] = {}
    navigated: list[str] = []
    findings: list[dict[str, Any]] = []
    for tc, out in loop.outcomes:
        if tc["name"] == "browser_navigate" and out.ok:
            navigated.append(page_meta(out.raw_text)[0] or tc["args"].get("url", ""))
        if out.ok and (p := parse_snapshot(out.raw_text)) and not any(_norm(p.url) == _norm(u) for u in pages):
            pages[p.url] = p
        if out.injection:
            findings.append({"type": "prompt_injection", "source": page_meta(out.raw_text)[0] or url,
                             "patterns": out.injection, "agent": "discovery"})

    # Harness grounding: make sure the start page and navigated pages were actually observed,
    # then fill remaining page budget with a bounded same-origin crawl of discovered links.
    harness_actions = 0
    targets: list[str] = [url, *navigated]
    i = 0
    while len(pages) < MAX_PAGES:
        if i >= len(targets):
            more = _crawl_candidates(pages, origin, targets)
            if not more:
                break
            targets += more
        target = targets[i]
        i += 1
        if len(pages) >= MAX_PAGES or any(_norm(target) == _norm(u) for u in pages):
            continue
        nav = await ctx.gateway.invoke("discovery", "browser_navigate", {"url": target}, span, origin="harness")
        snap = await ctx.gateway.invoke("discovery", "browser_snapshot", {}, span, origin="harness")
        harness_actions += 2
        if nav.ok and snap.ok and (p := parse_snapshot(snap.raw_text)) and not any(
                _norm(p.url) == _norm(u) for u in pages):
            pages[p.url] = p
        if snap.injection:
            findings.append({"type": "prompt_injection", "source": target, "patterns": snap.injection,
                             "agent": "discovery"})
    if not pages:
        raise RuntimeError("No page could be observed (is the site reachable and allowlisted?)")

    # Grounding: an error page counts as a *broken link* only if a real page links to it;
    # error pages reached through URLs the LLM invented are dropped as agent mistakes.
    linked: dict[str, list[str]] = {}
    for p in pages.values():
        if not p.status_note:
            for l in p.links:
                if l.url:
                    linked.setdefault(_norm(l.url), []).append(p.title or p.url)
    broken_links, dropped = [], []
    for u, p in list(pages.items()):
        if p.status_note:
            if _norm(u) in linked:
                broken_links.append({"url": u, "linked_from": sorted(set(linked[_norm(u)])), "note": p.status_note})
            else:
                dropped.append(u)
            del pages[u]
    if not pages:
        raise RuntimeError("Only error pages were observed")

    page_list = [p.model_dump() for p in pages.values()]
    summary = await structured_call(ctx, DiscoverySummary, [
        SystemMessage(prompts.DISCOVERY_SUMMARY),
        HumanMessage(f"Pages:\n{json.dumps(compact_pages(page_list))}\nAgent notes: {loop.final_text[:800]}"),
    ], parent=span, agent="discovery", label="Summarize discovery")
    if summary is None:  # deterministic fallback
        summary = DiscoverySummary(
            features=[f"{p.title or p.url}: {len(p.buttons)} buttons, {len(p.inputs)} inputs" for p in pages.values()],
            summary=f"Discovered {len(pages)} pages on {origin}.")

    discovery = {"start_url": url, "pages": page_list, "features": summary.features[:8],
                 "summary": summary.summary, "agent_notes": loop.final_text[:1500],
                 "llm_iterations": loop.iterations, "stop_reason": loop.stop_reason,
                 "harness_actions": harness_actions, "broken_links": broken_links,
                 "dropped_agent_urls": dropped}
    output = {"summary": summary.summary, "features": summary.features[:8],
              "pages": [{"url": p["url"], "title": p["title"], "links": len(p["links"]),
                         "buttons": len(p["buttons"]), "inputs": len(p["inputs"])} for p in page_list],
              "broken_links": broken_links, "dropped_agent_urls": dropped,
              "harness_actions": harness_actions, "findings": findings}
    return {"discovery": discovery, "findings": findings}, output
