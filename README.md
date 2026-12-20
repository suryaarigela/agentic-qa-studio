# Agentic QA Studio

Multi-agent AI website-testing platform with a real-time observability dashboard.
A LangGraph **supervisor** delegates to specialist agents that drive a real browser through the
**Microsoft Playwright MCP server**. In requirements mode the planner grounds its test cases in
uploaded business requirements through **RAG**, with requirement-to-test traceability. Every agent
step, retrieval, LLM call, tool selection and MCP call streams live (SSE) to an Angular dashboard as
an interactive execution graph.

![status](https://img.shields.io/badge/phase-4%20dashboard-blue)

| Capability | Status |
|---|---|
| Supervisor + Discovery, Planning, Execution and Reporting agents (LangGraph) | ✅ Phase 1 |
| Playwright MCP via a reusable, governed MCP client layer | ✅ Phase 1 |
| Live execution graph, node inspector, timeline, results, screenshots, history, replay, pause/cancel | ✅ Phase 1 |
| Guardrails: domain allowlist + SSRF, tool permissions, argument sanitization, prompt-injection detection, redaction, budgets, timeouts, retries, verdict grounding | ✅ Phase 1 |
| Defect Investigation agent (confirmed vs suspected, root-cause hypothesis), Filesystem MCP report export, GitHub MCP | ✅ Phase 2 |
| Human approval (LangGraph `interrupt`) before any GitHub issue is filed, approval panel | ✅ Phase 2 |
| RAG requirements-based testing: PDF/TXT/MD upload, requirement-aware chunking, local embeddings, sqlite-vec search, cited test cases, traceability matrix | ✅ Phase 3 |
| Story view: plain-English stage cards and live feed by default; click to zoom the graph into one stage | ✅ Phase 4 |
| Screenshot gallery with lightbox; Report tab (readable report, downloads, full screen, print / PDF) | ✅ Phase 4 |
| Persistent checkpointing, evals, Docker | Phase 5 |

## Quick start

Prerequisites: Python 3.12+ (uv installs it from `backend/.python-version`), [uv](https://docs.astral.sh/uv/),
Node 22.12+, Google Chrome, and an LLM: either [Ollama](https://ollama.com)
(`ollama pull qwen2.5:3b` and, for RAG, `ollama pull nomic-embed-text`) or an OpenAI-compatible API key.

```bash
cd backend && uv sync && cp .env.example .env    # edit .env to choose the LLM provider
cd ../frontend && npm install
cd .. && ./scripts/dev.sh
```

Open **http://localhost:4300**, keep the default URL (`http://127.0.0.1:8090/`, the bundled
demo store) and click **Start testing session**.

**Requirements-based testing (RAG):** in **Requirements library**, upload
[demo-cinema/requirements/reelseat-requirements.md](demo-cinema/requirements/reelseat-requirements.md),
set the URL to `http://127.0.0.1:8091/book.html?movie=neon-tide`, choose
**Requirements-based testing (RAG)** and describe what to verify (e.g. "the order total for adult
and child tickets"). The report gains a requirements traceability matrix.

| Service | URL |
|---|---|
| Dashboard (Angular) | http://localhost:4300 |
| API + OpenAPI docs (FastAPI) | http://localhost:8000/docs |
| Demo store (authorized test target) | http://127.0.0.1:8090 |
| Demo cinema "ReelSeat" (movie tickets, authorized test target, see [demo-cinema](demo-cinema/README.md)) | http://127.0.0.1:8091 |

> Use `127.0.0.1` rather than `localhost` for the demo site: Chrome may resolve `localhost` to IPv6.

## Configuration

All settings are environment variables (`backend/.env`, prefix `QA_`). See [.env.example](backend/.env.example).

| Variable | Purpose |
|---|---|
| `QA_LLM_PROVIDER` / `QA_LLM_MODEL` | `ollama` or `openai` (any OpenAI-compatible endpoint via `QA_OPENAI_BASE_URL`) |
| `QA_ALLOWED_DOMAINS` | Hosts that may be tested (`*.example.com` wildcards). Everything else is rejected. |
| `QA_BROWSER_ALLOWED_ORIGINS` | Browser-level origin allowlist passed to Playwright MCP (defense in depth) |
| `QA_MAX_SCENARIOS`, `QA_MAX_LLM_CALLS`, `QA_MAX_TOOL_CALLS`, `QA_MAX_RUN_SECONDS` | Execution budgets |
| `QA_GITHUB_TOKEN`, `QA_GITHUB_REPO` | Optional. Enables the GitHub MCP server (Docker image `ghcr.io/github/github-mcp-server:v2.3.0`). Use a fine-grained token limited to one repo with *Issues: read/write* and *Contents: read*. All GitHub calls are pinned to `QA_GITHUB_REPO`. |
| `QA_RESUME_ON_STARTUP`, `QA_MAX_RESUMES` | Continue unfinished runs from their SQLite checkpoint after a restart (default on, at most 2 resumes per run) |
| `QA_REQUIRE_DEFECT_REVIEW`, `QA_APPROVAL_TIMEOUT_S` | Human approval gate for defects / issue filing (default on, 30 min timeout: no decision = nothing published) |
| `QA_EMBEDDING_MODEL` | RAG embeddings: `nomic-embed-text` (Ollama) or an OpenAI embedding model when the provider is `openai` |
| `QA_RAG_TOP_K`, `QA_RAG_MIN_SCORE`, `QA_RAG_MAX_HITS`, `QA_RAG_CONTEXT_CHARS` | Retrieval depth, similarity floor and the planner's context budget for requirements |

- MCP servers: [backend/config/mcp_servers.yaml](backend/config/mcp_servers.yaml)
- Per-agent tool permissions: [backend/config/agents.yaml](backend/config/agents.yaml)

**Only test websites you are authorized to test.**

## Tests

```bash
cd backend && uv run pytest -q        # harness, security, routing, grounding, RAG unit tests
cd frontend && npx ng test --watch=false   # dashboard story builder (Vitest)
cd backend && uv run python -m evals.rag_retrieval   # retrieval eval: hit@1, recall@k, MRR (needs the embedding model)
cd frontend && npx ng build           # type-checked production build
```

## Model choice matters

The pipeline runs fully locally on `qwen2.5:3b` (CPU), which is enough to exercise every component,
but a 3B model often stops early or misreads pages. The harness compensates (completion
nudges, verdict grounding, fallbacks: see [AGENTS.md](docs/AGENTS.md)), and those overrides are
visible in the graph. A stronger model (e.g. `gpt-4.1-mini` or a 7B+ local model) gives
markedly better plans and verdicts with no code changes.

## Documentation

- [ARCHITECTURE.md](docs/ARCHITECTURE.md): components and design decisions
- [AGENTS.md](docs/AGENTS.md): agents, prompts, state, tools, guardrails
- [MCP-INTEGRATION.md](docs/MCP-INTEGRATION.md): MCP client layer, configuration, tool discovery
- [EXECUTION-FLOW.md](docs/EXECUTION-FLOW.md): LangGraph workflow, event streaming, dashboard
- [DEMO.md](docs/DEMO.md): 5-minute demo script for interviews, with fallbacks

## Repository layout

```
backend/
  app/agents/      supervisor, discovery, planner, executor, investigator, reporter, approval, runtime, graph
  app/mcp/         manager (connections, discovery), gateway (permissions, retries, tracing)
  app/rag/         ingest (parse + chunk), store (SQLite + sqlite-vec), service (embed, retrieve), traceability
  app/core/        events (spans + SSE bus), security, harness (budgets/cancel), store (SQLite)
  app/api/         REST + SSE routes
  config/          mcp_servers.yaml, agents.yaml
  tests/
frontend/src/app/  execution graph (Cytoscape), inspector, timeline, results, approval, requirements library
demo-site/         static shop with planted defects (authorized local target)
demo-cinema/       ReelSeat movie tickets with planted defects + requirements/ (demo BRD for RAG)
```
