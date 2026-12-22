"""REST + Server-Sent Events API."""
from __future__ import annotations

import asyncio
import json
from typing import Literal

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, ValidationError
from sse_starlette.sse import EventSourceResponse

from app.core.auth import COOKIE, session_cookie, session_from_scope
from app.core.security import SecurityError
from app.rag.ingest import IngestError

router = APIRouter(prefix="/api")
TERMINAL = {"completed", "failed", "cancelled", "interrupted"}


def _svc(request: Request):
    return request.app.state


@router.get("/health")
async def health(request: Request):
    return {"status": "ok", "active_runs": _svc(request).runs.active()}


class LoginRequest(BaseModel):
    password: str = Field(max_length=200)


@router.get("/auth/status")
async def auth_status(request: Request):
    sessions = _svc(request).sessions
    return {"required": sessions.required,
            "authenticated": not sessions.required or sessions.valid(session_from_scope(request.scope))}


@router.post("/auth/login")
async def login(body: LoginRequest, request: Request):
    st = _svc(request)
    if not st.sessions.required:
        return {"authenticated": True}
    client = request.client.host if request.client else "?"
    if not st.sessions.check_password(body.password):
        wait = st.limiter.allow("logins", client, st.settings.rate_limit_logins)
        if wait:
            raise HTTPException(429, "Too many failed sign-ins; try again in a minute",
                                headers={"Retry-After": str(int(wait))})
        raise HTTPException(401, "Wrong password")
    resp = JSONResponse({"authenticated": True})
    resp.headers["set-cookie"] = session_cookie(st.sessions.issue(), int(st.sessions.ttl),
                                                secure=request.url.scheme == "https")
    return resp


@router.post("/auth/logout")
async def logout():
    resp = JSONResponse({"authenticated": False})
    resp.headers["set-cookie"] = f"{COOKIE}=; Path=/api; HttpOnly; SameSite=Strict; Max-Age=0"
    return resp


@router.get("/config")
async def config(request: Request):
    s = _svc(request).settings
    return {"llm": {"provider": s.llm_provider, "model": s.llm_model},
            "allowed_domains": s.allowed_domain_list, "modes": ["exploratory", "requirements"],
            "default_url": s.default_url,
            "github": {"repo": s.github_repo, "configured": bool(s.github_token and s.github_repo)},
            "approval": {"required": s.require_defect_review, "timeout_s": s.approval_timeout_s},
            "rag": _svc(request).rag.status(),
            "budgets": {"max_scenarios": s.max_scenarios, "max_llm_calls": s.max_llm_calls,
                        "max_tool_calls": s.max_tool_calls, "max_run_seconds": s.max_run_seconds}}


@router.get("/mcp/servers")
async def mcp_servers(request: Request):
    return list(_svc(request).mcp.status.values())


@router.post("/runs", status_code=201)
async def create_run(request: Request):
    from app.runs import RunRequest
    try:
        body = RunRequest.model_validate(await request.json())
    except ValidationError as exc:
        raise HTTPException(422, detail=exc.errors(include_url=False, include_context=False)) from exc
    try:
        run_id = await _svc(request).runs.start(body)
    except SecurityError as exc:
        raise HTTPException(status_code=400, detail=f"Target rejected by security policy: {exc}") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"run_id": run_id}


@router.get("/runs")
async def list_runs(request: Request, limit: int = 50):
    return await _svc(request).store.list_runs(min(limit, 200))


@router.get("/runs/{run_id}")
async def get_run(run_id: str, request: Request):
    run = await _svc(request).store.get_run(run_id)
    if not run:
        raise HTTPException(404, "run not found")
    return run


@router.get("/runs/{run_id}/events")
async def get_events(run_id: str, request: Request, after: int = 0):
    return await _svc(request).store.get_events(run_id, after)


@router.get("/runs/{run_id}/approval")
async def get_approval(run_id: str, request: Request):
    pending = _svc(request).runs.pending_approval(run_id)
    if pending is None:
        raise HTTPException(404, "no approval pending for this run")
    return pending


@router.post("/runs/{run_id}/approval")
async def decide_approval(run_id: str, request: Request):
    """Human decision for a run paused at the approval interrupt (approved draft ids get filed)."""
    from app.runs import ApprovalDecision
    decision = ApprovalDecision.model_validate(await request.json())
    if not _svc(request).runs.decide(run_id, decision):
        raise HTTPException(409, "no approval pending for this run")
    return {"run_id": run_id, "approved": decision.approved}


# Registered after the approval routes so "/approval" is not captured by "{action}".
@router.post("/runs/{run_id}/{action}")
async def control_run(run_id: str, action: Literal["pause", "resume", "cancel"], request: Request):
    if not _svc(request).runs.control(run_id, action):
        raise HTTPException(409, "run is not active")
    return {"run_id": run_id, "action": action}


@router.get("/runs/{run_id}/stream")
async def stream(run_id: str, request: Request):
    """SSE: replays persisted events (from Last-Event-ID) then streams live ones."""
    st = _svc(request)
    run = await st.store.get_run(run_id)
    if not run:
        raise HTTPException(404, "run not found")
    last = int(request.headers.get("last-event-id") or request.query_params.get("after") or 0)

    async def gen():
        q = st.bus.subscribe(run_id)  # subscribe before replay: no gap
        try:
            seen = last
            for ev in await st.store.get_events(run_id, last):
                seen = ev["seq"]
                yield {"id": str(seen), "event": "execution", "data": json.dumps(ev)}
            current = await st.store.get_run(run_id)
            if current and current["status"] in TERMINAL and q.empty():
                yield {"event": "end", "data": current["status"]}
                return
            while True:
                if await request.is_disconnected():
                    return
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15)
                except asyncio.TimeoutError:
                    yield {"comment": "keep-alive"}
                    continue
                if ev["seq"] <= seen:
                    continue
                seen = ev["seq"]
                yield {"id": str(seen), "event": "execution", "data": json.dumps(ev)}
                if ev["type"] == "run" and ev.get("status") in TERMINAL:
                    yield {"event": "end", "data": ev["status"]}
                    return
        finally:
            st.bus.unsubscribe(run_id, q)

    return EventSourceResponse(gen(), ping=None)


@router.get("/artifacts/{run_id}/{name}")
async def artifact(run_id: str, name: str, request: Request):
    base = _svc(request).settings.artifacts_dir.resolve()
    path = (base / run_id / name).resolve()
    if base not in path.parents or not path.is_file():  # path traversal guard
        raise HTTPException(404, "artifact not found")
    return FileResponse(path)


# ---- Requirements documents (RAG knowledge base) ---------------------------------------------

class SearchRequest(BaseModel):
    query: str = Field(min_length=2, max_length=500)
    document_ids: list[str] = Field(default_factory=list, max_length=20)
    k: int = Field(default=4, ge=1, le=10)


@router.get("/documents")
async def list_documents(request: Request):
    return _svc(request).rag.list_documents()


@router.post("/documents", status_code=201)
async def upload_document(request: Request, file: UploadFile = File(...)):
    rag = _svc(request).rag
    limit = int(rag.s.rag_max_upload_mb * 1024 * 1024)
    data = await file.read(limit + 1)  # never read more than the limit (+1 to detect oversize)
    try:
        doc, created = await rag.ingest(file.filename or "document", data)
    except IngestError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - e.g. embedding model unavailable
        raise HTTPException(503, f"Could not index the document: {type(exc).__name__}: {exc}") from exc
    doc.pop("sha256", None)
    return {**doc, "created": created}


@router.get("/documents/{doc_id}/requirements")
async def document_requirements(doc_id: str, request: Request):
    rag = _svc(request).rag
    if not rag.store.get_document(doc_id):
        raise HTTPException(404, "document not found")
    return rag.requirements([doc_id])


@router.delete("/documents/{doc_id}")
async def delete_document(doc_id: str, request: Request):
    if not _svc(request).rag.delete(doc_id):
        raise HTTPException(404, "document not found")
    return {"deleted": doc_id}


@router.post("/documents/search")
async def search_documents(body: SearchRequest, request: Request):
    """Try a retrieval query outside a run (debugging / demo of the RAG pipeline)."""
    rag = _svc(request).rag
    ids = rag.usable_ids(body.document_ids)
    if not ids:
        raise HTTPException(400, "No usable documents to search")
    try:
        hits = await rag.search(body.query, ids, body.k)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(503, f"Retrieval failed: {type(exc).__name__}: {exc}") from exc
    return [{k: h[k] for k in ("ref", "score", "source", "text", "document", "page", "section", "req_ids", "flags")}
            for h in hits]
