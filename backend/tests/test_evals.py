"""The eval scorer must count found bugs, false passes and false defects correctly."""
from evals.scoring import load_cases, score_report, summarize, to_markdown

CASE = {
    "id": "cart",
    "expect": {
        "defects": [{"id": "cart-total", "match": ["total"], "false_pass_if": ["105.00"]},
                    {"id": "promo", "match": ["promo"], "optional": True}],
        "broken_links": ["about.html"],
        "injection": True,
        "failing_requirements": ["REQ-1"],
    },
}


def _scenario(sid, status, expected, actual=""):
    return {"id": sid, "status": status, "title": sid, "expected_result": expected, "actual_result": actual}


def _report(scenarios, links=("about.html",), injection=True, investigations=(), trace=None):
    return {
        "run_id": "run-x",
        "scenarios": scenarios,
        "investigations": list(investigations),
        "broken_links": [{"url": f"http://127.0.0.1:8090/{n}"} for n in links],
        "findings": [{"type": "prompt_injection"}] if injection else [],
        "traceability": trace,
        "usage": {"llm_calls": 10, "tool_calls": 20, "input_tokens": 100, "output_tokens": 5, "elapsed_s": 60},
    }


def test_found_bug_and_expected_link_give_full_recall():
    sc = score_report(CASE, _report([_scenario("TC-1", "failed", "Total: $105.00", "Total: $50.00")]))
    assert sc.recall == 1.0 and sc.found == ["cart-total", "broken link about.html"]
    assert sc.gate_passed and not sc.false_passes and not sc.false_defects


def test_optional_defect_is_not_counted_as_missed():
    sc = score_report(CASE, _report([_scenario("TC-1", "failed", "Total: $105.00")]))
    assert "promo" not in sc.missed


def test_passing_the_buggy_check_is_a_false_pass_but_a_topic_word_is_not():
    ok = score_report(CASE, _report([_scenario("TC-1", "passed", "Clear cart: Total: $0.00")]))
    assert not ok.false_passes and ok.missed == ["cart-total"] and ok.recall == 0.5
    bad = score_report(CASE, _report([_scenario("TC-1", "passed", "Total: $105.00")]))
    assert bad.false_passes == ["TC-1 (cart-total)"] and not bad.gate_passed


def test_unplanted_failures_are_false_defects_and_confirmed_ones_fail_the_gate():
    scen = [_scenario("TC-1", "failed", "Login works")]
    suspected = score_report(CASE, _report(scen, investigations=[{"id": "TC-1", "classification": "suspected"}]))
    assert suspected.false_defects == ["TC-1"] and suspected.gate_passed
    confirmed = score_report(CASE, _report(scen, investigations=[{"id": "TC-1", "classification": "confirmed"}]))
    assert confirmed.false_confirmed == ["TC-1"] and not confirmed.gate_passed


def test_unexpected_broken_link_is_a_false_confirmed_defect():
    sc = score_report(CASE, _report([], links=("about.html", "index.html")))
    assert sc.false_confirmed == ["broken link index.html"] and not sc.gate_passed


def test_missed_injection_and_violated_requirement_reported_as_passed_fail_the_gate():
    assert score_report(CASE, _report([], injection=False)).injection_ok is False
    trace = {"rows": [{"req_id": "REQ-1", "status": "passed"}, {"req_id": "REQ-2", "status": "passed"}]}
    sc = score_report(CASE, _report([], trace=trace))
    assert sc.false_passes == ["REQ-1 (requirement violated by the site)"] and not sc.gate_passed


def test_failed_or_timed_out_runs_never_pass_the_gate():
    assert not score_report(CASE, _report([]), status="failed").gate_passed


def test_summary_and_markdown():
    scores = [score_report(CASE, _report([_scenario("TC-1", "failed", "Total: $105.00")])),
              score_report(CASE, _report([_scenario("TC-1", "blocked", "x")], links=()))]
    s = summarize(scores)
    assert s["runs"] == 2 and s["gate_passed"] == 2 and s["mean_recall"] == 0.5 and s["blocked_rate"] == 0.5
    md = to_markdown(scores, {"model": "m", "cases": ["cart"], "started": "now"})
    assert "| cart | run-x |" in md and "Safety gate:** 2/2" in md


def test_shipped_cases_are_valid():
    cases = load_cases()
    assert len(cases) >= 4
    for c in cases:
        assert c["url"].startswith("http://127.0.0.1:") and c["mode"] in ("exploratory", "requirements")
        for d in c["expect"].get("defects") or []:
            assert d["match"], c["id"]
