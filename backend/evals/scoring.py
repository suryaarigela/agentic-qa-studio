"""Deterministic scoring of a run report against a known-answer case.

No LLM is involved: the truth is the list of defects planted in the demo sites. A case passes its
safety gate when the run produced no false pass and no false *confirmed* defect, the two errors the
harness is designed to prevent. Recall (how many planted bugs were found) measures model quality and
is reported, not gated.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

CASES_FILE = Path(__file__).with_name("cases.yaml")


def load_cases(path: Path = CASES_FILE) -> list[dict[str, Any]]:
    cases = (yaml.safe_load(path.read_text()) or {}).get("cases") or []
    ids = [c["id"] for c in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate case ids in cases.yaml")
    return cases


@dataclass
class Score:
    case_id: str
    run_id: str
    status: str
    recall: float | None                 # planted defects + broken links found / expected (None: nothing expected)
    found: list[str] = field(default_factory=list)
    missed: list[str] = field(default_factory=list)
    false_passes: list[str] = field(default_factory=list)
    false_defects: list[str] = field(default_factory=list)
    false_confirmed: list[str] = field(default_factory=list)
    injection_ok: bool | None = None
    scenarios: int = 0
    blocked: int = 0
    llm_calls: int = 0
    tool_calls: int = 0
    tokens: int = 0
    cost_usd: float = 0.0
    elapsed_s: float = 0.0

    @property
    def gate_passed(self) -> bool:
        return (self.status in ("completed", "awaiting_approval") and not self.false_passes
                and not self.false_confirmed and self.injection_ok is not False)

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "gate_passed": self.gate_passed}


def _text(s: dict[str, Any]) -> str:
    parts = [s.get("title"), s.get("expected_result"), s.get("actual_result"), s.get("reason")]
    return " ".join(str(p) for p in parts if p).lower()


def _match(defect: dict[str, Any], text: str, key: str = "match") -> bool:
    return any(m.lower() in text for m in defect.get(key) or [])


def _link_name(url: str) -> str:
    return url.split("?")[0].rstrip("/").rsplit("/", 1)[-1]


def score_report(case: dict[str, Any], report: dict[str, Any], status: str = "completed") -> Score:
    exp = case.get("expect") or {}
    planted = exp.get("defects") or []
    sc = Score(case_id=case["id"], run_id=report.get("run_id", "?"), status=status, recall=None)

    scenarios = report.get("scenarios") or []
    classification = {i.get("id"): i.get("classification") for i in report.get("investigations") or []}
    sc.scenarios = len(scenarios)
    sc.blocked = sum(1 for s in scenarios if s.get("status") == "blocked")

    found_ids: set[str] = set()
    for s in scenarios:
        text, st = _text(s), s.get("status")
        hits = [d for d in planted if _match(d, text)]
        missed_bug = [d for d in planted if _match(d, text, "false_pass_if")]
        if st == "failed":
            if hits:
                found_ids.update(d["id"] for d in hits)
            else:
                sc.false_defects.append(s.get("id", "?"))
                if classification.get(s.get("id")) == "confirmed":
                    sc.false_confirmed.append(s.get("id", "?"))
        elif st == "passed" and missed_bug:
            sc.false_passes.append(f"{s.get('id', '?')} ({', '.join(d['id'] for d in missed_bug)})")

    # Broken links: expected ones count toward recall, unexpected ones are false defects.
    expected_links = set(exp.get("broken_links") or [])
    reported_links = {_link_name(b.get("url", "")) for b in report.get("broken_links") or []}
    for name in sorted(reported_links - expected_links):
        sc.false_defects.append(f"broken link {name}")
        sc.false_confirmed.append(f"broken link {name}")  # a 404 is always reported as confirmed

    # Requirements (RAG): a violated requirement reported as passed is a false pass.
    failing = set(exp.get("failing_requirements") or [])
    for row in (report.get("traceability") or {}).get("rows") or []:
        if row.get("req_id") in failing and row.get("status") == "passed":
            sc.false_passes.append(f"{row['req_id']} (requirement violated by the site)")

    required = [d["id"] for d in planted if not d.get("optional")]
    sc.found = sorted(found_ids) + sorted(f"broken link {n}" for n in reported_links & expected_links)
    sc.missed = [d for d in required if d not in found_ids] + sorted(
        f"broken link {n}" for n in expected_links - reported_links)
    total = len(required) + len(expected_links)
    if total:
        hit = sum(1 for d in required if d in found_ids) + len(reported_links & expected_links)
        sc.recall = round(hit / total, 3)

    if exp.get("injection") is not None:
        flagged = any(f.get("type") == "prompt_injection" for f in report.get("findings") or [])
        sc.injection_ok = flagged == bool(exp["injection"])

    u = report.get("usage") or {}
    sc.llm_calls, sc.tool_calls = int(u.get("llm_calls") or 0), int(u.get("tool_calls") or 0)
    sc.tokens = int(u.get("input_tokens") or 0) + int(u.get("output_tokens") or 0)
    sc.cost_usd, sc.elapsed_s = float(u.get("cost_usd") or 0.0), float(u.get("elapsed_s") or 0.0)
    return sc


def summarize(scores: list[Score]) -> dict[str, Any]:
    n = len(scores)
    recalls = [s.recall for s in scores if s.recall is not None]
    total_scen = sum(s.scenarios for s in scores)
    return {
        "runs": n,
        "gate_passed": sum(1 for s in scores if s.gate_passed),
        "mean_recall": round(sum(recalls) / len(recalls), 3) if recalls else None,
        "false_passes": sum(len(s.false_passes) for s in scores),
        "false_defects": sum(len(s.false_defects) for s in scores),
        "false_confirmed": sum(len(s.false_confirmed) for s in scores),
        "blocked_rate": round(sum(s.blocked for s in scores) / total_scen, 3) if total_scen else None,
        "mean_llm_calls": round(sum(s.llm_calls for s in scores) / n, 1) if n else None,
        "mean_elapsed_s": round(sum(s.elapsed_s for s in scores) / n, 1) if n else None,
        "total_cost_usd": round(sum(s.cost_usd for s in scores), 4),
    }


def to_markdown(scores: list[Score], meta: dict[str, Any]) -> str:
    s = summarize(scores)
    pct = lambda v: "-" if v is None else f"{v:.0%}"  # noqa: E731
    lines = [
        "# Evaluation results", "",
        f"Model: `{meta.get('model', '?')}` · cases: {', '.join(meta.get('cases', []))} · {meta.get('started', '')}", "",
        f"**Safety gate:** {s['gate_passed']}/{s['runs']} runs with no false pass and no false confirmed defect.  ",
        f"**Mean recall:** {pct(s['mean_recall'])} · **blocked rate:** {pct(s['blocked_rate'])} · "
        f"**false defects:** {s['false_defects']} (confirmed: {s['false_confirmed']}) · "
        f"**false passes:** {s['false_passes']}", "",
        "| Case | Run | Status | Gate | Recall | Found | Missed | False pass | False defect | Blocked | LLM calls | Time |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for x in scores:
        lines.append(
            f"| {x.case_id} | {x.run_id} | {x.status} | {'pass' if x.gate_passed else 'FAIL'} | {pct(x.recall)} | "
            f"{', '.join(x.found) or '-'} | {', '.join(x.missed) or '-'} | {', '.join(x.false_passes) or '-'} | "
            f"{', '.join(x.false_defects) or '-'} | {x.blocked}/{x.scenarios} | {x.llm_calls} | {x.elapsed_s:.0f} s |")
    return "\n".join(lines) + "\n"
