"""Test Execution Agent: runs each scenario with LLM-selected Playwright MCP tools.

Per scenario: LLM tool loop -> harness evidence (screenshot + final snapshot)
-> LLM judge verdict (structured) -> deterministic validation of the verdict.
"""
from __future__ import annotations

import json
import re
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from app.agents import prompts
from app.agents.context import RunContext
from app.agents.runtime import structured_call, tool_loop
from app.agents.schemas import Verdict
from app.agents.state import QAState, agent_node
from app.core.events import Span
from app.agents.matching import ACTION_STEP, VALUE_TOKEN, name_score, step_element_names
from app.agents.snapshot import visible_texts
from app.core.security import wrap_untrusted

_TASK_STATUS = {"passed": "completed", "failed": "failed", "blocked": "skipped"}
INTERACTIONS = {"browser_click", "browser_type", "browser_select_option", "browser_press_key"}
_ACTION_VERBS = ACTION_STEP
_TYPING_VERBS = re.compile(r"\b(type|enter|fill|input|write|set)\b", re.I)
# Steps that put a value into a field: they need a successful browser_type / browser_select_option.
_VALUE_STEP = re.compile(r"^\s*(type|enter|fill|input|write)\b|\b(set|change|update)\b.*\bto\b|^\s*select\b.*\b(from|in)\b",
                         re.I)
_NAV_STEP = re.compile(r"\b(go to|navigate|open|visit|reload|refresh|back)\b", re.I)
VALUE_TOOLS = {"browser_type", "browser_select_option"}
_EVIDENCE = VALUE_TOKEN


def required_interactions(steps: list[str]) -> int:
    """Deterministic estimate of how many UI interactions a scenario needs."""
    return sum(bool(_ACTION_VERBS.match(s)) for s in steps)


_REF_NAME = re.compile(r'- \w+ "((?:[^"\\]|\\.)*)"[^\n]*\[ref=(\w+)\]')


def uncovered_steps(steps: list[str], interacted_refs: list[str], snapshots: list[str]) -> list[str]:
    """Step-coverage verification: each action step that names an element (in quotes) must have
    a successful interaction whose ref resolves to that element in an observed snapshot."""
    ref_names: dict[str, str] = {}
    for text in snapshots:
        for name, ref in _REF_NAME.findall(text):
            ref_names.setdefault(ref, name)
    touched = [ref_names.get(r, "") for r in interacted_refs]
    missing = []
    for step in steps:
        if any(not any(name_score(name, t) for t in touched if t) for name in step_element_names(step)):
            missing.append(step)
    return missing


def missing_value_entries(steps: list[str], actions: list[dict[str, Any]]) -> int:
    """How many value-entry steps ('set it to 2', 'enter an email') have no successful typing/select."""
    needed = sum(bool(_VALUE_STEP.search(st)) for st in steps)
    done = sum(1 for a in actions if a["tool"] in VALUE_TOOLS and a["ok"])
    return max(0, needed - done)


def navigated_mid_scenario(steps: list[str], actions: list[dict[str, Any]]) -> bool:
    """A browser_navigate after the first interaction resets page state, unless a step asks for it."""
    if any(_NAV_STEP.search(st) for st in steps):
        return False
    started = False
    for a in actions:
        if a["tool"] in INTERACTIONS and a["ok"]:
            started = True
        elif started and a["tool"] == "browser_navigate" and a["ok"]:
            return True
    return False


def ungrounded_evidence(actual: str, page_text: str) -> list[str]:
    """Values the judge cites (prices, 'Items: 2') that do not appear on the final page."""
    page = re.sub(r"\s+", "", page_text)
    return [tok for tok in _EVIDENCE.findall(actual or "") if re.sub(r"\s+", "", tok) not in page]


_SENTENCE = re.compile(r"[A-Z][^.!?\n]{8,120}[.!?]")


def ungrounded_messages(actual: str, page_text: str) -> list[str]:
    """UI-message-like sentences the judge presents as observed page text but which are not on the page.

    The Verdict schema asks for text *copied* from the evidence, so every such sentence must be found
    (case/whitespace-insensitive). Catches invented messages like "Please enter your email address."
    """
    def norm(t: str) -> str:
        return re.sub(r"\W+", "", t).lower()
    page = norm(page_text)
    return [m for m in _SENTENCE.findall(actual or "") if 3 <= len(m.split()) <= 18 and norm(m) not in page]


def _scenarios_to_run(state: QAState) -> list[dict[str, Any]]:
    scenarios = (state.get("plan") or {}).get("scenarios", [])
    prev = state.get("results")
    if prev:  # retry pass: only blocked scenarios
        blocked = {r["id"] for r in prev if r["status"] == "blocked"}
        return [s for s in scenarios if s["id"] in blocked]
    return scenarios


async def run_scenario(ctx: RunContext, sc: dict[str, Any], parent: Span) -> dict[str, Any]:
    task = await ctx.tracer.start("task", f"{sc['id']} · {sc['title']}", parent, agent="executor", scenario=sc)
    required = required_interactions(sc["steps"])
    action_steps = [st for st in sc["steps"] if _ACTION_VERBS.match(st)]

    def completion_check(res) -> str | None:
        done = sum(1 for tc, o in res.outcomes if tc["name"] in INTERACTIONS and o.ok)
        if done >= required:
            return None
        remaining = action_steps[done:]
        return (f"Not finished: {done} of {required} required interactions succeeded. Remaining steps: "
                f"{remaining}. Use browser_snapshot to get fresh refs, then perform the next step.")

    loop = await tool_loop(
        ctx, agent="executor", parent=task, system=prompts.EXECUTOR, completion_check=completion_check,
        user=(f"Scenario {sc['id']}: {sc['title']}\nStart URL: {sc['page_url']}\nSteps:\n"
              + "\n".join(f"{i}. {s}" for i, s in enumerate(sc["steps"], 1))
              + f"\nExpected result: {sc['expected_result']}"))

    # Deterministic evidence capture by the harness (not left to the LLM).
    shot = await ctx.gateway.invoke("executor", "browser_take_screenshot", {"type": "png"}, task, origin="harness")
    final = await ctx.gateway.invoke("executor", "browser_snapshot", {}, task, origin="harness")
    actions = [{"tool": tc["name"], "args": tc["args"], "ok": o.ok} for tc, o in loop.outcomes]
    successful = sum(a["ok"] for a in actions)
    interactions = sum(a["ok"] for a in actions if a["tool"] in INTERACTIONS)
    injection = sorted({p for _, o in loop.outcomes for p in o.injection} | set(final.injection))

    verdict = await structured_call(ctx, Verdict, [
        SystemMessage(prompts.JUDGE),
        HumanMessage(f"Scenario: {sc['title']}\nSteps: {sc['steps']}\nEXPECTED: {sc['expected_result']}\n"
                     f"Actions performed: {json.dumps(actions)[:2500]}\n"
                     f"Agent observation: {loop.final_text[:1200]}\n"
                     f"Visible text on the final page:\n{wrap_untrusted(chr(10).join(visible_texts(final.raw_text)), 'final page text')}"),
    ], parent=task, agent="executor", label=f"Verdict {sc['id']}")

    # Deterministic validation of the AI verdict.
    checks: list[str] = []
    if verdict is None and (concrete := _EVIDENCE.findall(sc["expected_result"])):
        # The LLM judge failed, but the plan states concrete values: assert them on the page instead.
        # The step-coverage checks below still apply, so unperformed steps stay 'blocked'.
        missing = ungrounded_evidence(sc["expected_result"], final.raw_text)
        status = "failed" if missing else "passed"
        actual = "; ".join([t for t in visible_texts(final.raw_text) if _EVIDENCE.search(t)][:6]) or \
            "; ".join(visible_texts(final.raw_text)[:6])
        reason = (f"Expected {missing} not shown on the page" if missing
                  else f"Expected values {concrete} shown on the page")
        checks.append(f"LLM verdict unavailable -> deterministic assertion on expected values {concrete}: {status}")
    elif verdict is None:
        status, actual, reason = "blocked", "No valid verdict could be produced", "verdict unavailable"
        checks.append("verdict schema invalid and no concrete expected values to assert -> blocked")
    else:
        status, actual, reason = verdict.status, verdict.actual_result, verdict.reason
    if successful == 0 and status != "blocked":
        checks.append(f"'{status}' overridden: no browser action succeeded -> blocked")
        status = "blocked"
    interacted = [o.args_used.get("target", "") for tc, o in loop.outcomes if tc["name"] in INTERACTIONS and o.ok]
    seen_snapshots = [o.raw_text for _, o in loop.outcomes if o.ok] + [final.raw_text]
    if status != "blocked" and (not_done := uncovered_steps(sc["steps"], interacted, seen_snapshots)):
        checks.append(f"'{status}' overridden: steps not performed on the named element {not_done} -> blocked")
        status = "blocked"
    if status != "blocked" and interactions < required:
        checks.append(f"'{status}' overridden: only {interactions}/{required} required interactions "
                      "succeeded (steps not performed) -> blocked")
        status = "blocked"
    if status != "blocked" and (n_missing := missing_value_entries(sc["steps"], actions)):
        checks.append(f"'{status}' overridden: {n_missing} value-entry step(s) without a successful typing/select "
                      "(values were not entered) -> blocked")
        status = "blocked"
    if status != "blocked" and navigated_mid_scenario(sc["steps"], actions):
        checks.append(f"'{status}' overridden: agent navigated to a URL mid-scenario (page state was reset; "
                      "no step asks for it) -> blocked")
        status = "blocked"
    if status != "blocked" and not any(_TYPING_VERBS.search(st) for st in sc["steps"]) and any(
            a["tool"] == "browser_type" and a["ok"] for a in actions):
        checks.append(f"'{status}' overridden: agent typed text although no step asks for it "
                      "(deviated from the scenario) -> blocked")
        status = "blocked"
    if status != "blocked" and verdict is not None and (invented := ungrounded_messages(actual, final.raw_text)):
        checks.append(f"'{status}' overridden: verdict quotes text that is not on the final page {invented} "
                      "(possible hallucination) -> blocked")
        status = "blocked"
    if status != "blocked" and (missing := ungrounded_evidence(actual, final.raw_text)):
        checks.append(f"'{status}' overridden: verdict cites values not on the final page {missing} "
                      "(possible hallucination) -> blocked")
        status = "blocked"
    # Deterministic assertion: concrete values the plan expects must be on the page once the steps ran.
    expected_missing = ungrounded_evidence(sc["expected_result"], final.raw_text)
    if status == "passed" and expected_missing:
        checks.append(f"'passed' overridden: expected values {expected_missing} are not on the final page -> failed")
        status, reason = "failed", f"Expected {expected_missing} not shown on the page"
        actual = actual or "; ".join(visible_texts(final.raw_text)[:8])
    v = await ctx.tracer.start("guardrail", f"Verdict validation {sc['id']}", task, agent="executor",
                               checks=["browser actions succeeded", "each named element was interacted with",
                                       f"interactions >= {required}", "every value-entry step typed/selected a value",
                                       "no URL navigation mid-scenario", "quoted messages present on final page",
                                       "no unrequested typing", "cited values present on final page",
                                       "expected values present on final page"],
                               expected_values_missing=expected_missing,
                               interactions=interactions, required=required, overrides=checks,
                               final_status=status)
    await v.end()

    result = {**sc, "status": status, "actual_result": actual, "reason": reason,
              "screenshot": shot.screenshot, "actions": actions, "llm_iterations": loop.iterations,
              "stop_reason": loop.stop_reason, "validation": checks, "injection": injection,
              "expected_missing": expected_missing, "final_page_text": visible_texts(final.raw_text)[:30],
              "interactions": {"performed": interactions, "required": required}}
    await task.end(_TASK_STATUS[status], verdict=status, actual_result=actual, reason=reason,
                   screenshot=shot.screenshot, validation=checks)
    return result


@agent_node("executor", task=lambda s: f"Execute {len(_scenarios_to_run(s))} approved scenario(s) in the browser",
            inputs=lambda s: {"planner_output": "test plan"})
async def executor_node(state: QAState, ctx: RunContext, span: Span) -> tuple[dict, dict]:
    todo = _scenarios_to_run(state)
    new = {}
    for sc in todo:
        new[sc["id"]] = await run_scenario(ctx, sc, span)
    merged = [new.get(r["id"], r) for r in (state.get("results") or [])] or list(new.values())
    findings = [{"type": "prompt_injection", "source": r["id"], "patterns": r["injection"], "agent": "executor"}
                for r in new.values() if r["injection"]]
    counts = {s: sum(r["status"] == s for r in merged) for s in ("passed", "failed", "blocked")}
    return ({"results": merged, "findings": findings},
            {"executed": len(new), "counts": counts,
             "results": [{"id": r["id"], "status": r["status"], "actual": r["actual_result"][:200]} for r in merged]})
