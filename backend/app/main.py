"""FastAPI entrypoint: wires store, event bus, MCP manager and run service."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router
from app.config import get_settings
from app.core.auth import GuardMiddleware, RateLimiter, Sessions
from app.core.events import EventBus
from app.core.store import Store
from app.mcp.manager import MCPClientManager
from app.rag.service import RagService
from app.runs import RunService

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    store = Store(settings.db_path)
    await store.open()
    bus = EventBus(store)
    otel = None
    if settings.otel_endpoint:
        from app.core.otel import OtelBridge
        otel = OtelBridge.from_endpoint(settings.otel_endpoint, settings.otel_service_name)
        bus.listeners.append(otel)
        logging.getLogger(__name__).info("OpenTelemetry export to %s", settings.otel_endpoint)
    mcp = MCPClientManager()
    app.state.settings, app.state.store, app.state.bus, app.state.mcp = settings, store, bus, mcp
    app.state.rag = RagService(settings)  # requirements knowledge base (SQLite + sqlite-vec)
    app.state.runs = RunService(settings, store, bus, mcp, app.state.rag)
    await app.state.runs.open()
    # Discover MCP tools in the background so the API is available immediately.
    owner = asyncio.create_task(mcp.serve(), name="mcp-owner")
    # Continue runs the previous process left unfinished (each re-opens its own MCP sessions).
    resumer = asyncio.create_task(app.state.runs.resume_unfinished(), name="resume-runs")
    try:
        yield
    finally:
        await app.state.runs.shutdown()
        await mcp.stop()
        try:
            await asyncio.wait_for(owner, timeout=10)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            owner.cancel()
        await store.close()
        app.state.rag.store.close()
        if otel:
            otel.shutdown()


_s = get_settings()
app = FastAPI(title="Agentic QA Studio", version="0.1.0", lifespan=lifespan)
_password = (_s.auth_password.get_secret_value() if _s.auth_password else "") or None  # empty = login off
app.state.sessions = Sessions(_password, _s.session_hours)
app.state.limiter = RateLimiter()
# Order: CORS (outermost) -> login and rate limits -> routes.
app.add_middleware(GuardMiddleware, sessions=app.state.sessions, limiter=app.state.limiter,
                   limits={"runs": _s.rate_limit_runs, "uploads": _s.rate_limit_uploads})
app.add_middleware(CORSMiddleware, allow_origins=_s.cors_origins.split(","),
                   allow_methods=["*"], allow_headers=["*"], allow_credentials=True)
if not _password:
    logging.getLogger(__name__).warning("Dashboard login is off (QA_AUTH_PASSWORD not set): "
                                        "keep the API on localhost")
app.include_router(router)
