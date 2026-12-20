"""Run service: creates runs, executes the LangGraph workflow, manages lifecycle."""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Any, Literal

from langgraph.types import Command
from pydantic import BaseModel, Field

from app.agents.context import RunContext
from app.agents.graph import build_graph
from app.config import Settings
from app.core.events import EventBus, Tracer
from app.core.harness import BudgetExceeded, RunBudget, RunCancelled, RunControl
from app.core.security import validate_target_url
from app.core.store import Store
from app.llm.factory import create_chat_model
from app.mcp.gateway import ToolGateway, ToolPolicy
from app.mcp.manager import MCPClientManager
from app.rag.service import RagService

log = logging.getLogger("runs")


class RunRequest(BaseModel):
    url: str = Field(examples=["http://127.0.0.1:8090/"])
    instructions: str = Field(default="", max_length=4000)
    mode: Literal["exploratory", "requirements"] = "exploratory"
    document_ids: list[str] = Field(default_factory=list, max_length=20,
                                    description="Requirements documents for RAG (requirements mode); empty = all")


class ApprovalDecision(BaseModel):
    approved: list[str] = Field(default_factory=list, description="Draft ids to file as GitHub issues")
    comment: str = Field(default="", max_length=1000)
    reviewer: str = Field(default="dashboard user", max_length=100)


class RunService:
    def __init__(self, settings: Settings, store: Store, bus: EventBus, mcp: MCPClientManager,
                 rag: RagService | None = None):
        self.settings, self.store, self.bus, self.mcp, self.rag = settings, store, bus, mcp, rag
        self.graph = build_graph()
        self.tasks: dict[str, asyncio.Task] = {}
        self.controls: dict[str, RunControl] = {}
        self.approvals: dict[str, tuple[asyncio.Future, dict[str, Any]]] = {}  # run_id -> (decision, payload)
        self.max_concurrent = asyncio.Semaphore(2)

    async def start(self, req: RunRequest) -> str:
        url = validate_target_url(req.url, self.settings.allowed_domain_list)  # raises SecurityError
        if req.mode == "requirements":
            usable = self.rag.usable_ids(req.document_ids) if self.rag else []
            if not usable:
                raise ValueError("Requirements-based testing needs at least one uploaded requirements document "
                                 "indexed with the current embedding model")
            req = req.model_copy(update={"document_ids": usable})
        run_id = f"run-{uuid.uuid4().hex[:10]}"
        await self.store.create_run(run_id, url, req.mode, req.instructions)
        s = self.settings
        control = RunControl(RunBudget(s.max_llm_calls, s.max_tool_calls, s.max_run_seconds))
        self.controls[run_id] = control
        self.tasks[run_id] = asyncio.create_task(self._execute(run_id, url, req, control), name=run_id)
        return run_id

    def _doc_names(self, ids: list[str]) -> list[str]:
        names = {d["id"]: d["name"] for d in self.rag.list_documents()} if self.rag else {}
        return [names.get(i, i) for i in ids]

    def control(self, run_id: str, action: Literal["pause", "resume", "cancel"]) -> bool:
        c = self.controls.get(run_id)
        if not c:
            return False
        getattr(c, action)()
        if action == "cancel" and run_id in self.approvals:  # stop waiting for a human
            self.approvals[run_id][0].cancel()
        asyncio.create_task(self._on_control(run_id, action))
        if action == "cancel" and (task := self.tasks.get(run_id)):
            # Cooperative cancel happens at the next checkpoint; hard-cancel if an LLM call is slow.
            asyncio.get_running_loop().call_later(5, lambda: task.done() or task.cancel())
        return True

    async def _on_control(self, run_id: str, action: str) -> None:
        status = {"pause": "paused", "resume": "running", "cancel": "cancelling"}[action]
        await self.store.update_run(run_id, status=status)
        await Tracer(self.bus, run_id).run_status(status)

    def pending_approval(self, run_id: str) -> dict[str, Any] | None:
        entry = self.approvals.get(run_id)
        return entry[1] if entry else None

    def decide(self, run_id: str, decision: ApprovalDecision) -> bool:
        """Deliver a human decision to a run paused at the approval interrupt."""
        entry = self.approvals.get(run_id)
        if not entry or entry[0].done():
            return False
        known = {d["draft_id"] for d in entry[1].get("drafts", [])}
        entry[0].set_result({"approved": [i for i in decision.approved if i in known], "comment": decision.comment,
                             "reviewer": decision.reviewer})
        return True

    async def _await_human(self, run_id: str, payload: dict[str, Any], control: RunControl,
                           tracer: Tracer) -> dict[str, Any]:
        """Run is paused by a LangGraph interrupt: wait for the dashboard decision (or time out)."""
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self.approvals[run_id] = (fut, payload)
        await self.store.update_run(run_id, status="awaiting_approval")
        await tracer.run_status("awaiting_approval", approval=payload)
        started = time.time()
        try:
            return await asyncio.wait_for(fut, timeout=self.settings.approval_timeout_s)
        except TimeoutError:
            return {"approved": [], "timed_out": True}
        finally:
            self.approvals.pop(run_id, None)
            control.budget.started += time.time() - started  # human think-time is not agent run time
            if not control.cancelled:
                await self.store.update_run(run_id, status="running")
                await tracer.run_status("running")

    async def _execute(self, run_id: str, url: str, req: RunRequest, control: RunControl) -> None:
        tracer = Tracer(self.bus, run_id)
        status, summary, result = "failed", None, None
        async with self.max_concurrent:
            await self.store.update_run(run_id, status="running")
            await tracer.run_status("running", llm={"provider": self.settings.llm_provider,
                                                    "model": self.settings.llm_model})
            request = await tracer.start("request", "User Request", None, url=url, mode=req.mode,
                                         instructions=req.instructions,
                                         **({"requirement_documents": self._doc_names(req.document_ids)}
                                            if req.mode == "requirements" else {}))
            stack = None
            try:
                mcp_span = await tracer.start("mcp_client", "MCP session setup", request,
                                              servers=[n for n, c in self.mcp.configs.items() if c.enabled])
                try:
                    conns, stack = await self.mcp.open_run_connections()
                except Exception as exc:
                    await mcp_span.fail(f"{type(exc).__name__}: {exc}")
                    raise
                await mcp_span.end("completed", connected={n: {"tools": len(c.tools), "scope": c.cfg.scope,
                                                                "server": c.server_info} for n, c in conns.items()})
                policy = ToolPolicy()
                ctx = RunContext(run_id=run_id, settings=self.settings, tracer=tracer, control=control,
                                 gateway=ToolGateway(run_id=run_id, conns=conns, policy=policy, tracer=tracer,
                                                     control=control, settings=self.settings),
                                 policy=policy, llm=create_chat_model(self.settings), request_node=request.id,
                                 rag=self.rag)
                graph_input: Any = {"run_id": run_id, "url": url, "instructions": req.instructions,
                                     "mode": req.mode, "document_ids": req.document_ids, "step": 0, "attempts": {}, "errors": [], "findings": [],
                                     "nodes": {}}
                config = {"configurable": {"thread_id": run_id},
                          "recursion_limit": self.settings.max_supervisor_steps * 2 + 10}
                while True:  # resume after each human-in-the-loop interrupt (state is checkpointed)
                    state = await self.graph.ainvoke(graph_input, config=config, context=ctx)
                    pending = state.get("__interrupt__")
                    if not pending:
                        break
                    decision = await self._await_human(run_id, pending[0].value, control, tracer)
                    graph_input = Command(resume=decision)
                report = state.get("report")
                status = "completed" if report else "failed"
                summary = (report or {}).get("summary") or "; ".join(e["error"] for e in state.get("errors", []))
                result = {"report": report, "plan": state.get("plan"), "discovery": state.get("discovery"),
                          "rag": state.get("rag"),
                          "brief": state.get("brief"), "errors": state.get("errors", []),
                          "usage": control.budget.snapshot(), "screenshots": ctx.gateway.screenshots}
                await request.end("completed" if report else "failed", usage=control.budget.snapshot())
            except (RunCancelled, asyncio.CancelledError):
                status, summary = "cancelled", "Cancelled by user"
                task = asyncio.current_task()
                while task and task.cancelling():  # hard-cancel: let cleanup below run normally
                    task.uncancel()
                await request.end("skipped", error="cancelled")
            except BudgetExceeded as exc:
                status, summary = "failed", str(exc)
                await request.fail(str(exc))
            except Exception as exc:  # noqa: BLE001
                log.exception("run failed run_id=%s", run_id)
                status, summary = "failed", f"{type(exc).__name__}: {exc}"
                await request.fail(summary)
            finally:
                await tracer.close_open("skipped" if status == "cancelled" else "failed",
                                        "run ended before this step completed")
                await self.store.update_run(run_id, status=status, summary=summary, result=result)
                await tracer.run_status(status, summary=summary, usage=control.budget.snapshot())
                if stack:  # tear down this run's isolated MCP servers (browser)
                    try:
                        await stack.aclose()
                    except BaseException as exc:  # noqa: BLE001 - best-effort cleanup
                        log.warning("mcp teardown error run_id=%s err=%r", run_id, exc)
                self.controls.pop(run_id, None)
                self.tasks.pop(run_id, None)

    async def shutdown(self) -> None:
        for c in self.controls.values():
            c.cancel()
        for t in list(self.tasks.values()):
            t.cancel()
        await asyncio.gather(*self.tasks.values(), return_exceptions=True)

    def active(self) -> dict[str, Any]:
        return {rid: {"paused": c.paused, "cancelled": c.cancelled} for rid, c in self.controls.items()}
