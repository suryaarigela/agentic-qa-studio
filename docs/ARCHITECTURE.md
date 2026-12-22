# Architecture

```mermaid
flowchart LR
  subgraph UI[Angular dashboard]
    G[Execution graph<br/>Cytoscape + dagre]
    I[Node inspector]
    T[Timeline / Results]
    S[RunStore<br/>event-sourced signals]
  end
  subgraph API[FastAPI]
    R[REST /api/runs ...]
    SSE[SSE /api/runs/:id/stream]
  end
  subgraph CORE[Backend core]
    RS[RunService<br/>task per run, pause/cancel]
    LG[LangGraph workflow<br/>supervisor + specialists]
    RT[Agent runtime<br/>LLM calls, tool loop, structured output]
    GW[ToolGateway<br/>policy, guards, retries, tracing]
    MM[MCPClientManager<br/>connections, discovery]
    EB[EventBus + Tracer]
    DB[(SQLite<br/>runs, events)]
    RAG[RagService<br/>ingest, embed, retrieve]
    VS[(rag.db<br/>SQLite + sqlite-vec)]
  end
  EMB[(Embeddings<br/>nomic-embed-text / OpenAI)]
  LLM[(LLM<br/>Ollama / OpenAI-compatible)]
  PW[[Playwright MCP server<br/>isolated headless Chrome per run]]

  S <-- EventSource --> SSE
  S --> R
  R --> RS --> LG --> RT
  RT --> LLM
  RT --> GW --> MM --> PW
  RT & GW & LG --> EB --> DB
  R -- upload / search --> RAG
  LG -- planner retrieval --> RAG --> VS
  RAG --> EMB
  EB --> SSE
```

## Key decisions

| Decision | Why |
|---|---|
| **Supervisor hub-and-spoke graph** (LangGraph `StateGraph`, conditional edges) | One place for routing, failure recovery and termination; specialists stay simple and isolated. |
| **LLM routing bounded by a deterministic policy** | `allowed_next(state)` computes valid transitions; the LLM chooses only when several are valid, and invalid choices are overridden. Dynamic, never unsafe. |
| **Official `mcp` SDK sessions + `langchain-mcp-adapters` for schemas** | Sessions must persist across calls so the browser keeps state; the adapter converts MCP tool schemas into LangChain tools for `bind_tools`. Calls go through our gateway for governance. |
| **Run-scoped MCP servers** | Playwright MCP is spawned per run (`--isolated`, headless), so runs never share cookies or pages. Shared-scope servers (Filesystem, GitHub) are long-lived; GitHub only starts when a token and repo are configured. |
| **Everything is a span** | Request → supervisor → routing → agent → LLM → tool selection → MCP client → MCP server → MCP tool → tool response → agent output. Spans are emitted as patch events, persisted, and streamed. |
| **Event sourcing for the UI** | Live view, history and replay all fold the same event list, so there is a single rendering code path. |
| **Deterministic grounding around the LLM** | Discovery facts come from parsed accessibility snapshots; verdicts are checked against the final page. The LLM decides, the harness verifies. |
| **SQLite + in-memory LangGraph checkpointer** | Zero-ops for Phase 1. Persistent checkpointing (resume after crash) lands in Phase 5. |
| **RAG in SQLite with `sqlite-vec`** | One small extension and one file, no extra server. Exact cosine search is fast at requirements-document scale; the same float32 blobs fall back to numpy when a Python build cannot load SQLite extensions. Chroma was rejected because its `onnxruntime` dependency has no Intel-macOS wheels. |
| **Requirement-aware chunking** | Lines starting with an id (`REQ-PRC-02`, `FR-3` ...) become one chunk each, prefixed by their section heading, so retrieval returns whole, citable requirements. Other prose goes through LangChain's `RecursiveCharacterTextSplitter`. |
| **Retrieval is deterministic, the plan is not** | Queries come from the user's instructions, the supervisor's focus areas and discovered features; the LLM only uses the retrieved text. Citations it invents are removed by validation, so traceability can be trusted. |
| **SSE rather than WebSockets** | Server → client only, auto-reconnect with `Last-Event-ID` resume, works through the dev proxy. |

## Component map

| Path | Responsibility |
|---|---|
| `app/runs.py` | Validates the target, creates the run, opens run-scoped MCP sessions, invokes the graph, settles status |
| `app/agents/graph.py` | Graph wiring |
| `app/agents/state.py` | `QAState` (shared state + reducers) and the `agent_node` wrapper (tracing, failure isolation, hand-off edges) |
| `app/agents/runtime.py` | `call_llm`, `structured_call` (validate → repair → fallback), `tool_loop` (bounded ReAct + completion checks), context compaction |
| `app/mcp/manager.py` | Server configs, stdio/HTTP/SSE transports, lifecycle, tool discovery |
| `app/mcp/gateway.py` | `ToolPolicy` + `ToolGateway`: permission boundary, arg sanitization, URL guard, timeout/retry, screenshot capture, injection scan |
| `app/rag/ingest.py` | PDF/TXT/MD parsing (pypdf), requirement-id extraction, chunking with page and section metadata, injection scan |
| `app/rag/store.py` | `VectorStore`: documents, chunks (+ float32 embeddings), requirements catalog; top-k cosine search |
| `app/rag/service.py` | `RagService`: dedupe by hash, embed (with model task prefixes), multi-query retrieval, score floor, context budget |
| `app/rag/traceability.py` | Requirement → test cases → status matrix and coverage |
| `app/core/events.py` | `EventBus` (persist + fan-out) and `Tracer`/`Span` |
| `app/core/security.py` | URL allowlist + SSRF, redaction, injection heuristics, untrusted-content wrapping |
| `app/core/harness.py` | Budgets, pause/cancel checkpoints, bounded retries |
| `frontend/src/app/run-store.ts` | Folds events into nodes/edges; live stream and replay |
| `frontend/src/app/graph/execution-graph.ts` | Cytoscape rendering, status colours, animations, compact mode, auto-follow |

## Security model

- **Target authorization:** host allowlist, http(s) only, no URL credentials, DNS-resolved private/metadata IPs rejected unless the host is explicitly allowlisted. This is enforced at run creation **and** on every tool argument named `url`, and again in the browser via `--allowed-origins`.
- **Tool permissions:** per-agent allowlists, plus a global deny for `browser_evaluate`, `browser_run_code_unsafe`, `browser_file_upload` and similar. LLM-supplied `filename` arguments are stripped, so there are no uncontrolled disk writes.
- **Untrusted documents:** uploads are limited by size, type (PDF magic bytes checked) and count; chunks with instruction-like text are flagged at ingestion, and retrieved requirements are wrapped as untrusted data in the planner prompt.
- **Untrusted content:** tool output is wrapped in `<untrusted>` tags, and the system prompt states the policy. Heuristic injection detection emits a guardrail node and a report finding.
- **Redaction:** secrets in event payloads (tokens, keys, password fields, card numbers) are redacted before persistence or streaming.
- **Bounded execution:** LLM/tool/time budgets, per-agent iteration caps, output-token caps, timeouts, bounded retries, cooperative and hard cancellation.
- **Dashboard access:** with `QA_AUTH_PASSWORD` set, every `/api` route except `/api/health` and `/api/auth/*` needs a session cookie (HMAC-signed expiry, HttpOnly, SameSite=Strict, `Path=/api`). Cookies rather than a bearer header because the browser's `EventSource` cannot send headers but does send cookies. Login and rate limits are pure ASGI middleware (`app/core/auth.py`), so the SSE stream is never buffered.
- **Rate limits:** per client IP and minute for starting runs, uploading documents and failed sign-ins (HTTP 429 with `Retry-After`). In memory, which suits a single backend process.

## Operations (Phase 5)

| Concern | Implementation |
|---|---|
| Failure recovery | LangGraph state is checkpointed to `data/checkpoints.db` (`AsyncSqliteSaver`); unfinished runs resume after a restart, at most `QA_MAX_RESUMES` times |
| Deployment | `docker-compose.yml`: `frontend` (nginx, proxies `/api` with SSE buffering off), `backend` (non-root, Chromium and MCP servers baked in, `qa-data` volume, health check), `demo-sites` |
| CI | `.github/workflows/ci.yml`: backend and dashboard tests, production build, no-LLM end-to-end smoke test (`scripts/smoke_test.py`), Docker build |
| Evaluations | `backend/evals/`: retrieval metrics, and end-to-end runs scored against the demo sites' planted defects with a safety gate (no false pass, no false confirmed defect) |
| Observability | Dashboard events are the primary trace. `app/core/otel.py` mirrors the same events to OpenTelemetry (OTLP/HTTP) as one trace per run, with GenAI token attributes; LangSmith works through LangChain's own env vars |

```mermaid
flowchart LR
  ev[EventBus.emit] --> db[(SQLite events)]
  ev --> sse[SSE subscribers: dashboard]
  ev --> otel[OtelBridge] --> otlp[OTLP collector: Jaeger, Tempo, Honeycomb]
```
