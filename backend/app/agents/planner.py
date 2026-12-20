"""Test Planning Agent: structured scenario generation with deterministic validation."""
from __future__ import annotations

import json
import re
from urllib.parse import urlsplit

from langchain_core.messages import HumanMessage, SystemMessage

from app.agents import prompts
from app.agents.context import RunContext
from app.agents.discovery import compact_pages
from app.agents.matching import VALUE_TOKEN, concrete_values, name_score, step_element_names
from app.agents.runtime import structured_call
from app.agents.schemas import TestPlan, TestScenario
from app.agents.state import QAState, agent_node
from app.core.events import Span
from app.core.security import UNTRUSTED_POLICY, wrap_untrusted
from app.rag.ingest import REQ_ID
from app.rag.service import build_queries, merge_hits


_REQ_ANY = re.compile(rf"\b{REQ_ID}\b", re.IGNORECASE)
_QUOTED = re.compile(r"'([^']{2,60})'|\"([^\"]{2,60})\"")


def ungrounded_elements(sc: TestScenario, element_names: list[str]) -> list[str]:
    """Quoted UI element names in action steps that do not exist on any discovered page."""
    return [name for step in sc.steps for name in step_element_names(step)
            if not any(name_score(name, n) for n in element_names if n)]


def validate_plan(plan: TestPlan, page_urls: list[str], start_url: str, limit: int,
                  element_names: list[str] | None = None) -> tuple[list[TestScenario], list[str]]:
    """Deterministic validation/repair of LLM output. Returns (scenarios, repairs)."""
    repairs: list[str] = []
    host = urlsplit(start_url).netloc
    out: list[TestScenario] = []
    for sc in plan.scenarios:
        if urlsplit(sc.page_url).netloc != host:
            repairs.append(f"{sc.id}: page_url '{sc.page_url}' off-site -> start URL")
            sc.page_url = start_url
        elif sc.page_url not in page_urls and sc.page_url.rstrip("/") not in [u.rstrip("/") for u in page_urls]:
            repairs.append(f"{sc.id}: page_url not among discovered pages (kept, same host)")
        if element_names is not None and (missing := ungrounded_elements(sc, element_names)):
            repairs.append(f"{sc.id} dropped: references UI elements not found on the site {missing}")
            continue
        out.append(sc)
    if len(out) > limit:
        repairs.append(f"trimmed {len(out) - limit} scenario(s) to the max of {limit}")
        out = out[:limit]
    for i, sc in enumerate(out, 1):
        sc.id = f"TC-{i}"
    return out, repairs


def requirement_labels(req_block: str) -> list[str]:
    """Quoted UI labels in requirement text, e.g. "Purchase tickets" or "Email"."""
    return [a or b for a, b in _QUOTED.findall(req_block) if len(a or b) <= 40]


def _req_key(ref: str) -> str:
    """Normalise requirement ids the model may rewrite: 'req-prc-4' == 'REQ-PRC-04'."""
    return re.sub(r"(?<=[-_])0+(?=\d)", "", ref.strip().strip("[]").upper().replace("_", "-"))


def validate_traceability(scenarios: list[TestScenario], allowed: list[str]) -> list[str]:
    """Keep only requirement ids that were actually retrieved (no invented citations)."""
    keys = {_req_key(a): a for a in allowed}
    repairs = []
    for sc in scenarios:
        valid, bad = [], []
        for rid in sc.requirement_ids:
            (valid if _req_key(rid) in keys else bad).append(keys.get(_req_key(rid), rid))
        if not valid:  # the model may cite ids in the title/steps instead of the field
            text = " ".join([sc.title, sc.expected_result, *sc.steps])
            valid = [keys[k] for k in (_req_key(m) for m in _REQ_ANY.findall(text)) if k in keys]
        if bad:
            repairs.append(f"{sc.id}: removed requirement ids that were not retrieved {bad}")
        sc.requirement_ids = list(dict.fromkeys(valid))
        if not sc.requirement_ids:
            repairs.append(f"{sc.id}: not traced to any retrieved requirement")
    return repairs


async def link_untraced(ctx: RunContext, scenarios: list[TestScenario], doc_ids: list[str],
                        allowed: list[str]) -> dict[str, dict]:
    """Deterministic traceability fallback: link a scenario the model left uncited to the most similar
    retrieved requirement (embedding similarity >= rag_auto_link_score). Returned separately so the
    report can label these links as automatic, never as the model's own citation."""
    links: dict[str, dict] = {}
    for sc in scenarios:
        if sc.requirement_ids:
            continue
        hits = [h for h in await ctx.rag.search(f"{sc.title}. {sc.expected_result}", doc_ids, k=6)
                if h["ref"] in allowed]
        # 1) exact value match: the requirement states the scenario's expected value (e.g. 'Total: $41.50')
        values = concrete_values(sc.expected_result)
        overlap = [(len(values & concrete_values(h["text"])), h) for h in hits] if values else []
        best_overlap = max(overlap, key=lambda x: (x[0], x[1]["score"]), default=(0, None))
        if best_overlap[0] > 0:
            h = best_overlap[1]
            sc.requirement_ids = [h["ref"]]
            links[sc.id] = {"ref": h["ref"], "score": h["score"], "method": f"expected value match ({best_overlap[0]})"}
            continue
        # 2) semantic similarity above the threshold
        if hits and hits[0]["score"] >= ctx.settings.rag_auto_link_score:
            sc.requirement_ids = [hits[0]["ref"]]
            links[sc.id] = {"ref": hits[0]["ref"], "score": hits[0]["score"], "method": "embedding similarity"}
    return links


def _hit_view(h: dict) -> dict:
    return {"ref": h["ref"], "score": h["score"], "source": h["source"], "text": h["text"][:300],
            **({"injection_patterns": h["flags"]} if h.get("flags") else {})}


async def retrieve_requirements(state: QAState, ctx: RunContext, span: Span) -> tuple[dict, str, list[dict]]:
    """RAG step of the Test Planning Agent: query -> embed -> vector search -> merge -> budget.

    Returns (rag_state, prompt_block, findings). Every query is its own traced graph node.
    """
    rag, s, t = ctx.rag, ctx.settings, ctx.tracer
    if rag is None:
        raise RuntimeError("Requirements mode needs the RAG service")
    doc_ids = rag.usable_ids(state.get("document_ids"))
    if not doc_ids:
        raise RuntimeError("Requirements mode: no usable requirements documents (upload one first)")
    names = {d["id"]: d["name"] for d in rag.list_documents()}
    disc = state.get("discovery") or {}
    queries = build_queries(state["instructions"], state.get("brief"), disc.get("features"), s.rag_max_queries)
    root = await t.start("rag", "RAG retrieval", span, agent="planner",
                         task="Retrieve business requirements relevant to this test session",
                         knowledge_base=[names.get(i, i) for i in doc_ids], embedding_model=s.embedding_model,
                         vector_store=rag.store.backend, queries=queries, top_k=s.rag_top_k,
                         min_score=s.rag_min_score, context_budget_chars=s.rag_context_chars)
    try:
        per_query = []
        for q in queries:
            await ctx.control.checkpoint()
            qs = await t.start("rag", f"Vector search: {q[:48]}", root, agent="planner", query=q,
                               top_k=s.rag_top_k, embedding_model=s.embedding_model)
            try:
                hits = await rag.search(q, doc_ids)
            except Exception as exc:  # noqa: BLE001 - embedding endpoint down etc.
                await qs.fail(f"{type(exc).__name__}: {exc}")
                raise
            await qs.end("completed", documents=[_hit_view(h) for h in hits])
            per_query.append((q, hits))
        merged = merge_hits(per_query, min_score=s.rag_min_score, max_hits=s.rag_max_hits,
                            budget_chars=s.rag_context_chars)
    except Exception as exc:
        await root.fail(f"{type(exc).__name__}: {exc}")
        raise
    catalog = rag.requirements(doc_ids)
    findings = [{"type": "prompt_injection", "source": f"document {h['source']}", "patterns": h["flags"],
                 "agent": "planner"} for h in merged.hits if h.get("flags")]
    await root.end("completed", documents=[_hit_view(h) for h in merged.hits], selected=merged.refs,
                   dropped_by_budget=merged.dropped, below_min_score=merged.below_threshold,
                   requirements_in_documents=len(catalog),
                   context_chars=sum(len(h["text"]) for h in merged.hits),
                   **({"injection_warnings": len(findings)} if findings else {}))
    block = "\n\n".join(f"[{h['ref']}] ({h['source']})\n{h['text']}" for h in merged.hits)
    rag_state = {"document_ids": doc_ids, "documents": [names.get(i, i) for i in doc_ids], "queries": queries,
                 "retrieved": [_hit_view(h) for h in merged.hits], "refs": merged.refs,
                 # Values the requirements state (full text, not the 300-char view): expected values that
                 # match these count as confirmed evidence for the Defect Investigation Agent.
                 "anchor_values": sorted({v for h in merged.hits for v in VALUE_TOKEN.findall(h["text"])}),
                 "catalog": [{k: r[k] for k in ("req_id", "text", "document", "page", "section")} for r in catalog],
                 "node": root.id}
    return rag_state, block, findings


_SUBMIT = re.compile(r"\b(submit|send|continue|checkout|log ?in|sign ?(in|up)|register|purchase|buy|pay|save|"
                     r"subscribe|search|apply|confirm|book|order)\b", re.I)


def fallback_plan(pages: list[dict], limit: int) -> list[TestScenario]:
    """Deterministic smoke tests when the LLM cannot produce a valid plan."""
    scenarios = []
    for p in pages:
        submit = next((b for b in p["buttons"] if _SUBMIT.search(b)), None)
        if p["inputs"] and submit:
            scenarios.append(TestScenario(id="", title=f"Submit form on {p['title']} with empty fields",
                                          priority="high", page_url=p["url"],
                                          steps=[f"Click the '{submit}' button without filling any field"],
                                          expected_result="A validation message is shown and the form is not accepted"))
        elif p["buttons"]:
            scenarios.append(TestScenario(id="", title=f"Use '{p['buttons'][0]}' on {p['title']}", priority="medium",
                                          page_url=p["url"], steps=[f"Click the '{p['buttons'][0]}' button"],
                                          expected_result="The page updates to reflect the action"))
    for i, sc in enumerate(scenarios[:limit], 1):
        sc.id = f"TC-{i}"
    return scenarios[:limit]


@agent_node("planner", task=lambda s: ("Retrieve requirements (RAG) and generate traceable test scenarios"
                                       if s.get("mode") == "requirements"
                                       else "Generate prioritized test scenarios from discovery results"),
            inputs=lambda s: {"discovery_output": "discovery results"})
async def planner_node(state: QAState, ctx: RunContext, span: Span) -> tuple[dict, dict]:
    disc, brief = state["discovery"] or {}, state.get("brief") or {}
    pages = disc.get("pages", [])
    n = ctx.settings.max_scenarios
    update: dict = {}
    req_block, allowed_refs = "", []
    if state.get("mode") == "requirements":
        rag_state, req_block, findings = await retrieve_requirements(state, ctx, span)
        allowed_refs = rag_state["refs"]
        update = {"rag": rag_state, "findings": findings}
    system = prompts.PLANNER.format(n=n) + (prompts.PLANNER_REQUIREMENTS if req_block else "")
    user = (f"User instructions: {state['instructions'] or '(none)'}\n"
            f"Mission brief: {json.dumps(brief)}\n"
            f"Discovered features: {disc.get('features')}\n"
            f"Discovered pages:\n{json.dumps(compact_pages(pages))}\n"
            f"Links that returned error pages: {json.dumps(disc.get('broken_links', []))}")
    if req_block:
        user += "\n\nRetrieved requirements (cite their [ids] in requirement_ids):\n" + wrap_untrusted(
            req_block, "requirements documents")
    # Context engineering: planner sees compact page facts and only the retrieved requirements.
    plan = await structured_call(ctx, TestPlan, [SystemMessage(f"{system}\n\n{UNTRUSTED_POLICY}"), HumanMessage(user)],
                                 parent=span, agent="planner", label="Generate test plan",
                                 max_output_tokens=ctx.settings.planner_max_output_tokens)

    source = "llm"
    if plan and plan.scenarios:
        names = [x for p in pages for x in (p["buttons"] + [l["name"] for l in p["links"]] + p["headings"]
                                            + [i.split(": ", 1)[-1] for i in p["inputs"]])]
        # UI labels quoted in the retrieved requirements are also grounded: some controls (e.g. a
        # checkout form) only appear after an interaction, so discovery cannot see them yet.
        names += requirement_labels(req_block)
        scenarios, repairs = validate_plan(plan, [p["url"] for p in pages], state["url"], n, names)
        if not scenarios:
            scenarios, source = fallback_plan(pages, n), "fallback"
            repairs.append("no grounded LLM scenario left: deterministic fallback used")
    else:
        scenarios, repairs, source = fallback_plan(pages, n), ["LLM plan invalid: deterministic fallback used"], "fallback"
    if not scenarios:
        raise RuntimeError("No test scenarios could be generated")
    checks = ["same-host start URLs", "steps reference real UI elements", f"max {n} scenarios",
              "non-empty steps", "unique ids"]
    auto_links: dict[str, dict] = {}
    if req_block:
        trace_repairs = validate_traceability(scenarios, allowed_refs)
        if source == "llm":  # generic fallback scenarios are not derived from requirements: never auto-link them
            auto_links = await link_untraced(ctx, scenarios, update["rag"]["document_ids"], allowed_refs)
        repairs += [r for r in trace_repairs if r.split(":")[0] not in auto_links]
        repairs += [f"{i}: auto-linked to {a['ref']} by {a['method']}, similarity {a['score']:.2f} (the model cited none)"
                    for i, a in auto_links.items()]
        checks.append("requirement ids were retrieved (no invented citations)")
    v = await ctx.tracer.start("guardrail", "Plan validation", span, agent="planner",
                               checks=checks, repairs=repairs, source=source)
    await v.end()
    data = {"scenarios": [s.model_dump() for s in scenarios], "source": source, "repairs": repairs,
            **({"auto_links": auto_links} if auto_links else {})}
    output = {"scenarios": [{"id": s.id, "title": s.title, "priority": s.priority,
                             **({"requirements": s.requirement_ids} if req_block else {})} for s in scenarios],
              "source": source, "repairs": repairs}
    if req_block:
        output["retrieved_requirements"] = allowed_refs
    return {"plan": data, **update}, output
