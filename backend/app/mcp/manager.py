"""MCP client manager: multi-server connections, lifecycle and tool discovery.

* Servers are declared in config/mcp_servers.yaml (stdio / streamable_http / sse).
* `scope: shared` servers hold one long-lived session for the whole app.
* `scope: run` servers get a fresh process per test run (e.g. an isolated
  browser per run) opened/closed by the run's own task.
* Tools are discovered dynamically with `list_tools()` and converted to
  LangChain tools with `langchain-mcp-adapters` (schemas for LLM binding).
  Invocation goes through `ToolGateway` (permissions, retries, tracing).
"""
from __future__ import annotations

import asyncio
import logging
import time
from contextlib import AsyncExitStack
from datetime import timedelta
from typing import Any, Literal

from langchain_core.tools import BaseTool
from langchain_mcp_adapters.tools import load_mcp_tools
from mcp import ClientSession, StdioServerParameters
from mcp.client.sse import sse_client
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamablehttp_client
from mcp.types import CallToolResult, Tool
from pydantic import BaseModel, Field

from app.config import config_vars, load_yaml

log = logging.getLogger("mcp")


class MCPServerConfig(BaseModel):
    name: str
    enabled: bool = True
    enabled_if: list[str] = Field(default_factory=list)  # settings/env vars that must be non-empty
    transport: Literal["stdio", "streamable_http", "sse"] = "stdio"
    scope: Literal["shared", "run"] = "shared"
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    url: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    timeout_s: float = 30.0
    connect_timeout_s: float = 60.0
    max_retries: int = 1

    def describe(self) -> str:
        return self.url if self.transport != "stdio" else f"{self.command} {' '.join(self.args[:2])}…"


class MCPConnection:
    """One live MCP client session to one server."""

    def __init__(self, cfg: MCPServerConfig):
        self.cfg = cfg
        self.session: ClientSession | None = None
        self.tools: list[Tool] = []
        self.lc_tools: dict[str, BaseTool] = {}
        self.server_info: dict[str, Any] = {}
        self._stack: AsyncExitStack | None = None
        self.connected_at: float | None = None

    async def connect(self) -> None:
        stack = AsyncExitStack()
        try:
            async with asyncio.timeout(self.cfg.connect_timeout_s):
                if self.cfg.transport == "stdio":
                    import os
                    params = StdioServerParameters(command=self.cfg.command or "", args=self.cfg.args,
                                                   env={**os.environ, **self.cfg.env})
                    read, write = await stack.enter_async_context(stdio_client(params))
                elif self.cfg.transport == "streamable_http":
                    read, write, _ = await stack.enter_async_context(
                        streamablehttp_client(self.cfg.url or "", headers=self.cfg.headers))
                else:
                    read, write = await stack.enter_async_context(sse_client(self.cfg.url or "", headers=self.cfg.headers))
                session = await stack.enter_async_context(
                    ClientSession(read, write, read_timeout_seconds=timedelta(seconds=self.cfg.timeout_s + 15)))
                init = await session.initialize()
                self.tools = (await session.list_tools()).tools
                # LangChain tool conversion (schemas used for LLM tool binding)
                lc = await load_mcp_tools(session, server_name=self.cfg.name)
                self.lc_tools = {t.name: t for t in lc}
        except BaseException:
            await stack.aclose()
            raise
        self._stack, self.session = stack, session
        self.server_info = {"name": init.serverInfo.name, "version": init.serverInfo.version,
                            "protocol": init.protocolVersion}
        self.connected_at = time.time()
        log.info("mcp connected server=%s tools=%d", self.cfg.name, len(self.tools))

    async def close(self) -> None:
        if self._stack:
            try:
                await self._stack.aclose()
            except Exception as exc:  # noqa: BLE001 - best-effort shutdown
                log.warning("mcp close error server=%s err=%s", self.cfg.name, exc)
        self._stack, self.session = None, None

    async def call(self, tool: str, args: dict[str, Any]) -> CallToolResult:
        if not self.session:
            raise ConnectionError(f"MCP server '{self.cfg.name}' is not connected")
        return await self.session.call_tool(tool, args)


class MCPClientManager:
    """Owns server configs, shared connections and the tool catalog."""

    def __init__(self) -> None:
        raw = load_yaml("mcp_servers.yaml").get("servers", {})
        self.configs = {name: MCPServerConfig(name=name, **cfg) for name, cfg in raw.items()}
        env = config_vars()
        missing: dict[str, list[str]] = {}
        for name, cfg in self.configs.items():
            missing[name] = [v for v in cfg.enabled_if if not env.get(v)]
            if missing[name]:
                cfg.enabled = False  # e.g. GitHub without a token: degrade gracefully
        self.shared: dict[str, MCPConnection] = {}
        self.ready = asyncio.Event()  # set once start-up discovery has finished (success or failure)
        self.status: dict[str, dict[str, Any]] = {
            n: {"name": n, "state": "disabled" if not c.enabled else "pending", "scope": c.scope,
                "transport": c.transport, "endpoint": c.describe(), "tools": [],
                "error": f"not configured: set {', '.join(missing[n])}" if missing[n] else None}
            for n, c in self.configs.items()
        }

    def available(self, name: str) -> bool:
        return self.status.get(name, {}).get("state") in ("connected", "available")

    async def start(self) -> None:
        """Connect shared servers; probe run-scoped servers for tool discovery."""
        for name, cfg in self.configs.items():
            if not cfg.enabled:
                continue
            conn = MCPConnection(cfg)
            self.status[name]["state"] = "connecting"
            try:
                await conn.connect()
                self._record(conn, "connected" if cfg.scope == "shared" else "available")
                if cfg.scope == "shared":
                    self.shared[name] = conn
                else:
                    await conn.close()
            except Exception as exc:  # noqa: BLE001
                self.status[name].update(state="error", error=f"{type(exc).__name__}: {exc}")
                log.error("mcp start failed server=%s err=%r", name, exc)

    def _record(self, conn: MCPConnection, state: str) -> None:
        self.status[conn.cfg.name].update(
            state=state, error=None, server=conn.server_info,
            tools=[{"name": t.name, "description": (t.description or "")[:200],
                    "read_only": bool(t.annotations and t.annotations.readOnlyHint)} for t in conn.tools])

    async def serve(self) -> None:
        """Owner task for shared sessions: MCP/anyio contexts must close in the task that opened them."""
        self._stop = asyncio.Event()
        try:
            try:
                await self.start()
            finally:
                self.ready.set()
            await self._stop.wait()
        finally:
            for conn in self.shared.values():
                await conn.close()
            self.shared.clear()

    async def stop(self) -> None:
        if getattr(self, "_stop", None):
            self._stop.set()

    async def open_run_connections(self) -> tuple[dict[str, MCPConnection], AsyncExitStack]:
        """Fresh connections for run-scoped servers (must be closed by the same task)."""
        # A run started right after boot must not silently miss a shared server that is still
        # connecting (e.g. the GitHub MCP Docker container): wait for start-up discovery, bounded.
        if not self.ready.is_set():
            wait_s = max((c.connect_timeout_s for c in self.configs.values() if c.enabled and c.scope == "shared"),
                         default=0) + 10
            try:
                await asyncio.wait_for(self.ready.wait(), timeout=wait_s)
            except TimeoutError:
                log.warning("mcp start-up still incomplete after %ss; run continues without pending servers", wait_s)
        stack = AsyncExitStack()
        conns: dict[str, MCPConnection] = dict(self.shared)
        for name, cfg in self.configs.items():
            if cfg.enabled and cfg.scope == "run":
                conn = MCPConnection(cfg)
                await conn.connect()
                stack.push_async_callback(conn.close)
                conns[name] = conn
                self._record(conn, "available")
        return conns, stack
