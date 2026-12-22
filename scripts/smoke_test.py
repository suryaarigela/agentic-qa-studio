"""End-to-end smoke test against a running stack. Needs no LLM, so it runs in CI.

    python scripts/smoke_test.py [--api http://127.0.0.1:8000] [--target http://127.0.0.1:8090/]

Checks: the API is up, MCP servers started and listed their tools, the URL policy rejects
disallowed targets, a real run starts on the demo site and streams events over SSE, and
cancelling it ends the run. Exits non-zero on the first failure.
"""
from __future__ import annotations

import argparse
import json
import sys
import time

import httpx


def check(ok: bool, what: str) -> None:
    print(("PASS " if ok else "FAIL ") + what, flush=True)
    if not ok:
        sys.exit(1)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://127.0.0.1:8000")
    ap.add_argument("--target", default="http://127.0.0.1:8090/")
    args = ap.parse_args()
    api = httpx.Client(base_url=args.api, timeout=30)

    deadline = time.monotonic() + 120
    while True:
        try:
            if api.get("/api/health").status_code == 200:
                break
        except httpx.TransportError:
            pass
        if time.monotonic() > deadline:
            check(False, "backend answers /api/health within 120 s")
        time.sleep(2)
    check(True, "backend answers /api/health")

    cfg = api.get("/api/config").json()
    check(cfg.get("modes") == ["exploratory", "requirements"], "config lists both testing modes")

    # MCP servers connect in the background after startup: wait until none is still connecting.
    deadline = time.monotonic() + 120
    while True:
        servers = {s["name"]: s for s in api.get("/api/mcp/servers").json()}
        settling = [n for n, s in servers.items() if s.get("state") in ("pending", "connecting")]
        if not settling or time.monotonic() > deadline:
            break
        time.sleep(2)
    for name in ("playwright", "filesystem"):
        s = servers.get(name) or {}
        check(s.get("state") in ("connected", "available") and bool(s.get("tools")),
              f"MCP server {name} started and listed {len(s.get('tools') or [])} tools")

    for bad in ("http://example.com/", "http://169.254.169.254/latest/meta-data", "file:///etc/passwd"):
        r = api.post("/api/runs", json={"url": bad, "instructions": "smoke"})
        check(r.status_code == 400, f"URL policy rejects {bad} (HTTP {r.status_code})")

    r = api.post("/api/runs", json={"url": args.target, "instructions": "Smoke test: open the home page."})
    check(r.status_code == 201, f"run accepted for {args.target} (HTTP {r.status_code})")
    run_id = r.json()["run_id"]

    kinds: set[str] = set()
    with api.stream("GET", f"/api/runs/{run_id}/stream", timeout=httpx.Timeout(30, read=30)) as stream:
        start = time.monotonic()
        for line in stream.iter_lines():
            if line.startswith("data:"):
                ev = json.loads(line[5:])
                kinds.add((ev.get("node") or {}).get("kind") or ev.get("type", "?"))
            if "agent" in kinds or time.monotonic() - start > 25:
                break
    check(bool(kinds), f"SSE stream delivered live events ({', '.join(sorted(kinds))})")

    api.post(f"/api/runs/{run_id}/cancel")
    status, deadline = "?", time.monotonic() + 90
    while time.monotonic() < deadline:
        status = api.get(f"/api/runs/{run_id}").json()["status"]
        if status in ("cancelled", "failed", "completed"):
            break
        time.sleep(2)
    check(status in ("cancelled", "failed", "completed"), f"run ended after cancel (status: {status})")
    events = api.get(f"/api/runs/{run_id}/events").json()
    check(len(events) > 0, f"{len(events)} events persisted for replay")
    print("Smoke test passed.")


if __name__ == "__main__":
    main()
