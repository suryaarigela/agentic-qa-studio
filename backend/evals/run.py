"""Run the evaluation suite against a running backend, or score existing runs.

    uv run python -m evals.run                         # every case, one real run each
    uv run python -m evals.run --case store-cart-total --repeat 3
    uv run python -m evals.run --score store-cart-total=run-500b50d0e1   # no new run, score a past one

Live runs go through the public API, exactly as the dashboard does. When a run stops at the
approval step, the runner REJECTS every issue draft (nothing is filed on GitHub) so it can finish.
Results go to data/evals/<timestamp>/results.json and summary.md.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

from evals.scoring import Score, load_cases, score_report, summarize, to_markdown

REPO = Path(__file__).resolve().parents[2]
OUT_DIR = Path(__file__).resolve().parents[1] / "data" / "evals"
TERMINAL = {"completed", "failed", "cancelled", "interrupted"}


def _upload(api: httpx.Client, rel_path: str) -> str:
    path = REPO / rel_path
    with path.open("rb") as fh:
        r = api.post("/api/documents", files={"file": (path.name, fh, "text/markdown")})
    r.raise_for_status()
    return r.json()["id"]


def run_case(api: httpx.Client, case: dict, *, timeout_s: int) -> Score:
    doc_ids = [_upload(api, p) for p in case.get("documents") or []]
    body = {"url": case["url"], "instructions": case.get("instructions", ""),
            "mode": case.get("mode", "exploratory"), "document_ids": doc_ids}
    r = api.post("/api/runs", json=body)
    r.raise_for_status()
    run_id = r.json()["run_id"]
    print(f"[{case['id']}] started {run_id}", flush=True)

    deadline, status, rejected = time.monotonic() + timeout_s, "running", False
    while time.monotonic() < deadline:
        status = api.get(f"/api/runs/{run_id}").json()["status"]
        if status in TERMINAL:
            break
        if status == "awaiting_approval" and not rejected:
            api.post(f"/api/runs/{run_id}/approval", json={
                "approved": [], "reviewer": "eval-runner",
                "comment": "Evaluation run: drafts are scored, never filed."})
            rejected = True
            print(f"[{case['id']}] approval step reached: all drafts rejected (nothing filed)", flush=True)
        time.sleep(5)
    else:
        api.post(f"/api/runs/{run_id}/cancel")
        status = "timed out"

    r = api.get(f"/api/artifacts/{run_id}/report.json")
    report = r.json() if r.status_code == 200 else {"run_id": run_id}
    sc = score_report(case, report, status)
    print(f"[{case['id']}] {status}: gate {'pass' if sc.gate_passed else 'FAIL'}, recall {sc.recall}", flush=True)
    return sc


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--api", default="http://127.0.0.1:8000")
    ap.add_argument("--case", action="append", help="case id (repeatable); default: all cases")
    ap.add_argument("--repeat", type=int, default=1, help="runs per case, to see run-to-run variance")
    ap.add_argument("--timeout", type=int, default=1800, help="seconds per run before it is cancelled")
    ap.add_argument("--score", action="append", metavar="CASE=RUN_ID",
                    help="score an existing run instead of starting one (repeatable)")
    args = ap.parse_args(argv)

    cases = {c["id"]: c for c in load_cases()}
    unknown = [c for c in args.case or [] if c not in cases]
    if unknown:
        ap.error(f"unknown case(s): {', '.join(unknown)}; known: {', '.join(cases)}")

    scores: list[Score] = []
    with httpx.Client(base_url=args.api, timeout=60) as api:
        config = api.get("/api/config").json()
        if args.score:
            for item in args.score:
                case_id, _, run_id = item.partition("=")
                if case_id not in cases or not run_id:
                    ap.error(f"--score needs CASE=RUN_ID with a known case, got {item!r}")
                run = api.get(f"/api/runs/{run_id}").json()
                report = api.get(f"/api/artifacts/{run_id}/report.json").json()
                scores.append(score_report(cases[case_id], report, run.get("status", "?")))
        else:
            for case_id in args.case or list(cases):
                for _ in range(args.repeat):
                    scores.append(run_case(api, cases[case_id], timeout_s=args.timeout))

    started = datetime.now().strftime("%Y%m%d-%H%M%S")
    meta = {"model": (config.get("llm") or {}).get("model") or config.get("llm_model", "?"),
            "cases": sorted({s.case_id for s in scores}), "started": started}
    out = OUT_DIR / started
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(
        {"meta": meta, "summary": summarize(scores), "runs": [s.to_dict() for s in scores]}, indent=2))
    md = to_markdown(scores, meta)
    (out / "summary.md").write_text(md)
    print("\n" + md + f"\nSaved to {out}")
    return 0 if all(s.gate_passed for s in scores) else 1


if __name__ == "__main__":
    sys.exit(main())
