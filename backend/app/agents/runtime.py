"""Agent runtime: traced LLM calls, bounded tool-calling loop, validated structured output.

This is the harness every specialist agent runs inside:
* each LLM invocation is a node (model, prompt preview, tokens, cost, tool calls)
* each tool the LLM selects becomes Tool Selection -> MCP Client -> ... nodes
* loops are bounded by per-agent max_iterations and run-level budgets
* message history is compacted to a character budget (oldest tool output first)
* structured outputs are schema-validated, repaired once, then fall back to
  deterministic code supplied by the caller.
"""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any, Callable, TypeVar

import httpx
from langchain_core.messages import (AIMessage, BaseMessage, HumanMessage, SystemMessage,
                                     ToolMessage)
from pydantic import BaseModel

from app.agents.context import RunContext
from app.core.events import Span
from app.core.harness import with_retries
from app.core.security import UNTRUSTED_POLICY
from app.llm.factory import estimate_cost
from app.mcp.gateway import ToolOutcome

M = TypeVar("M", bound=BaseModel)
_LLM_RETRYABLE = (ConnectionError, httpx.TransportError)


def _preview(messages: list[BaseMessage], last: int = 4) -> list[dict[str, Any]]:
    out = []
    for m in messages[-last:]:
        content = m.content if isinstance(m.content, str) else json.dumps(m.content)
        item: dict[str, Any] = {"role": m.type, "content": content[:2000]}
        if isinstance(m, AIMessage) and m.tool_calls:
            item["tool_calls"] = [{"name": t["name"], "args": t["args"]} for t in m.tool_calls]
        out.append(item)
    return out


def compact_messages(messages: list[BaseMessage], budget_chars: int) -> tuple[list[BaseMessage], int]:
    """Token-budget management: elide the oldest tool outputs until under budget."""
    size = sum(len(str(m.content)) for m in messages)
    if size <= budget_chars:
        return messages, 0
    out, elided = list(messages), 0
    tool_idx = [i for i, m in enumerate(out) if isinstance(m, ToolMessage)][:-1]  # keep latest intact
    for i in tool_idx:
        if size <= budget_chars:
            break
        old = out[i]
        stub = "[older tool output elided by context manager to stay within token budget]"
        size -= len(str(old.content)) - len(stub)
        out[i] = ToolMessage(content=stub, tool_call_id=old.tool_call_id)  # type: ignore[attr-defined]
        elided += 1
    return out, elided


async def _account(ctx: RunContext, span: Span, msg: AIMessage | None) -> dict[str, Any]:
    usage = (msg.usage_metadata if msg is not None else None) or {}
    tin, tout = int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0))
    cost = estimate_cost(ctx.settings, tin, tout)
    b = ctx.control.budget
    b.input_tokens += tin
    b.output_tokens += tout
    b.cost_usd += cost
    return {"tokens": {"input": tin, "output": tout, "total": tin + tout}, "cost_usd": round(cost, 6)}


async def call_llm(ctx: RunContext, messages: list[BaseMessage], *, parent: Span | str, agent: str,
                   label: str, tools: list | None = None, purpose: str = "") -> tuple[AIMessage, Span]:
    await ctx.control.checkpoint(llm=True)
    msgs, elided = compact_messages(messages, ctx.settings.context_chars)
    span = await ctx.tracer.start(
        "llm", label, parent, agent=agent, purpose=purpose, provider=ctx.settings.llm_provider,
        model=ctx.settings.llm_model, tools_offered=[t.name for t in tools or []], prompt=_preview(msgs),
        context_chars=sum(len(str(m.content)) for m in msgs), elided_messages=elided)
    model = ctx.llm.bind_tools(tools) if tools else ctx.llm
    try:
        resp: AIMessage = await with_retries(lambda: model.ainvoke(msgs), retries=1,
                                             timeout_s=ctx.settings.llm_timeout_s, retry_on=_LLM_RETRYABLE)
    except Exception as exc:
        await span.fail(f"{type(exc).__name__}: {exc}")
        raise
    acct = await _account(ctx, span, resp)
    await span.end("completed", output=str(resp.content)[:3000],
                   tool_calls=[{"name": t["name"], "args": t["args"]} for t in resp.tool_calls], **acct)
    return resp, span


_REPAIR_TEMPERATURE = 0.4


def _variant(ctx: RunContext, *, temperature: float | None = None, max_tokens: int | None = None):
    """Copy of the run's chat model with other sampling settings (temperature / output-token cap)."""
    upd: dict = {}
    if temperature is not None:
        upd["temperature"] = max(ctx.settings.llm_temperature, temperature)
    if max_tokens:
        upd["num_predict" if ctx.settings.llm_provider == "ollama" else "max_tokens"] = max_tokens
    if not upd:
        return ctx.llm
    try:
        return ctx.llm.model_copy(update=upd)
    except Exception:  # noqa: BLE001 - non-pydantic test doubles
        return ctx.llm


async def structured_call(ctx: RunContext, schema: type[M], messages: list[BaseMessage], *,
                          parent: Span | str, agent: str, label: str,
                          max_output_tokens: int | None = None) -> M | None:
    """Schema-constrained LLM output, validated by Pydantic, with one repair attempt.

    Returns None when the model cannot produce a valid object; callers then use a
    deterministic fallback (and the graph shows validation='fallback').
    max_output_tokens: per-call output cap for long structured outputs (e.g. test plans).
    """
    cap = max_output_tokens or ctx.settings.llm_max_output_tokens
    runnable = _variant(ctx, max_tokens=max_output_tokens).with_structured_output(schema, include_raw=True)
    msgs = list(messages)
    aborted = False
    for attempt in (1, 2):
        if attempt == 2 and aborted:
            # A greedy (temperature 0) decode that looped once will loop again: retry slightly warmer.
            runnable = _variant(ctx, temperature=_REPAIR_TEMPERATURE, max_tokens=max_output_tokens) \
                .with_structured_output(schema, include_raw=True)
        await ctx.control.checkpoint(llm=True)
        span = await ctx.tracer.start(
            "llm", label if attempt == 1 else f"{label} (repair)", parent, agent=agent,
            provider=ctx.settings.llm_provider, model=ctx.settings.llm_model,
            structured_output=schema.__name__, prompt=_preview(msgs, last=2))
        try:
            out = await with_retries(lambda: runnable.ainvoke(msgs), retries=1,
                                     timeout_s=ctx.settings.llm_timeout_s, retry_on=_LLM_RETRYABLE)
        except Exception as exc:  # noqa: BLE001 - provider/parse failure -> repair or fallback
            aborted = True
            await span.fail(f"{type(exc).__name__}: {exc}", validation="error",
                            **({"repair": f"next attempt at temperature {_REPAIR_TEMPERATURE}"} if attempt == 1 else {}))
            continue
        acct = await _account(ctx, span, out.get("raw"))
        parsed, err = out.get("parsed"), out.get("parsing_error")
        if parsed is not None:
            await span.end("completed", output=parsed.model_dump(), validation="passed", **acct)
            return parsed
        truncated = (acct.get("tokens") or {}).get("output", 0) >= cap
        reason = f"output hit the {cap}-token cap (JSON cut off)" if truncated else f"Schema validation failed: {err}"
        await span.fail(reason, validation="truncated" if truncated else "failed",
                        output=str(getattr(out.get("raw"), "content", ""))[:2000], **acct)
        msgs = msgs + [HumanMessage(
            "Your previous answer was too long and was cut off. Answer again with ONLY valid JSON for "
            f"{schema.__name__}, keeping it short (fewer items, at most 5 short steps each)." if truncated else
            f"Your previous answer did not match the required JSON schema ({err}). "
            f"Answer again with ONLY valid JSON for {schema.__name__}.")]
    return None


@dataclass
class LoopResult:
    final_text: str
    outcomes: list[tuple[dict[str, Any], ToolOutcome]] = field(default_factory=list)
    iterations: int = 0
    stop_reason: str = "completed"


CompletionCheck = Callable[[LoopResult], "str | None"]


async def tool_loop(ctx: RunContext, *, agent: str, parent: Span, system: str, user: str,
                    max_iterations: int | None = None, completion_check: CompletionCheck | None = None,
                    max_nudges: int = 2) -> LoopResult:
    """ReAct-style loop: the LLM picks tools from the agent's registered set.

    `completion_check` lets the harness reject a premature "I'm done": it returns a
    nudge message (sent back to the LLM) or None when the work is complete.
    """
    nudges = 0
    tools = ctx.gateway.tools_for(agent)
    limit = max_iterations or ctx.policy.max_iterations(agent)
    messages: list[BaseMessage] = [SystemMessage(f"{system}\n\n{UNTRUSTED_POLICY}"), HumanMessage(user)]
    result = LoopResult(final_text="")
    for i in range(limit):
        result.iterations = i + 1
        resp, llm_span = await call_llm(ctx, messages, parent=parent, agent=agent, tools=tools,
                                        label=f"LLM call #{i + 1}", purpose="tool selection")
        messages.append(resp)
        if not resp.tool_calls:
            result.final_text = str(resp.content)
            nudge = completion_check(result) if completion_check and nudges < max_nudges else None
            if nudge and i + 1 < limit:
                nudges += 1
                g = await ctx.tracer.start("guardrail", f"Completion check: nudge {nudges}", parent, agent=agent,
                                           check="all scenario steps performed", action=nudge)
                await g.end()
                messages.append(HumanMessage(f"HARNESS: {nudge}"))
                continue
            return result
        for tc in resp.tool_calls:
            sel = await ctx.tracer.start("tool_selection", f"Selected {tc['name']}", llm_span, agent=agent,
                                         tool=tc["name"], arguments=tc["args"],
                                         registered=ctx.gateway.has_tool(agent, tc["name"]))
            await sel.end()
            outcome = await ctx.gateway.invoke(agent, tc["name"], dict(tc["args"]), sel)
            result.outcomes.append((tc, outcome))
            messages.append(ToolMessage(content=outcome.llm_text, tool_call_id=tc["id"]))
        await asyncio.sleep(0)
    result.stop_reason = f"max_iterations ({limit}) reached"
    result.final_text = "Stopped by harness: iteration limit reached."
    return result
