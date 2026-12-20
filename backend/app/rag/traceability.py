"""Requirements-to-test traceability (deterministic, no LLM)."""
from __future__ import annotations

from typing import Any

_RANK = {"failed": 0, "blocked": 1, "passed": 2}


def requirement_status(statuses: list[str]) -> str:
    """Worst result wins: any failure means the requirement is not met."""
    if not statuses:
        return "planned"
    return min(statuses, key=lambda s: _RANK.get(s, 1))


def build_traceability(catalog: list[dict[str, Any]], retrieved: list[str],
                       scenarios: list[dict[str, Any]], auto_links: dict[str, Any] | None = None) -> dict[str, Any]:
    """Matrix of every requirement in the selected documents vs. the test cases that verify it.

    catalog: requirements extracted at ingestion (req_id, text, document, page, section)
    retrieved: refs the RAG step gave the planner
    scenarios: executed results (or planned scenarios) with requirement_ids and optional status
    auto_links: scenario id -> link made by embedding similarity (labelled, not a model citation)
    """
    auto = set(auto_links or {})
    by_req: dict[str, list[dict[str, Any]]] = {}
    for sc in scenarios:
        for rid in sc.get("requirement_ids") or []:
            by_req.setdefault(rid, []).append(sc)
    rows = []
    seen = set()
    for r in catalog:
        rid = r["req_id"]
        if rid in seen:
            continue
        seen.add(rid)
        tests = by_req.get(rid, [])
        if tests:
            status = requirement_status([t["status"] for t in tests if t.get("status")])
        else:
            status = "retrieved, not tested" if rid in retrieved else "not covered"
        rows.append({"req_id": rid, "text": r["text"], "source": _source(r), "tests": [t["id"] for t in tests],
                     "auto_linked": [t["id"] for t in tests if t["id"] in auto], "status": status})
    # Cited chunks without explicit requirement ids (documents that do not number their requirements)
    for rid, tests in by_req.items():
        if rid not in seen:
            rows.append({"req_id": rid, "text": "(document passage)", "source": rid, "tests": [t["id"] for t in tests],
                         "auto_linked": [t["id"] for t in tests if t["id"] in auto], "status": requirement_status([t["status"] for t in tests if t.get("status")])})
    tested = [r for r in rows if r["tests"]]
    summary = {
        "requirements": len(catalog),
        "tested": sum(1 for r in tested if r["req_id"] in seen),
        "passed": sum(1 for r in tested if r["status"] == "passed"),
        "failed": sum(1 for r in tested if r["status"] == "failed"),
        "blocked": sum(1 for r in tested if r["status"] == "blocked"),
        "untraced_tests": [s["id"] for s in scenarios if not s.get("requirement_ids")],
        "auto_linked_tests": sorted(auto),
    }
    summary["coverage_pct"] = round(100 * summary["tested"] / summary["requirements"]) if catalog else 0
    return {"rows": rows, "summary": summary}


def _source(r: dict[str, Any]) -> str:
    parts = [r.get("document") or ""]
    if r.get("page"):
        parts.append(f"p.{r['page']}")
    if r.get("section"):
        parts.append(f"§ {r['section']}")
    return ", ".join(p for p in parts if p)
