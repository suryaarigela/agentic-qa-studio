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

### Run with Docker Compose

```bash
ollama serve                      # on the host; the containers reach it at host.docker.internal
docker compose up --build         # dashboard: http://localhost:4300
```

Three containers: `frontend` (nginx serving the dashboard and proxying `/api`, including the SSE
stream), `backend` (API, agents, Playwright MCP with Chromium, Filesystem MCP, running as a
non-root user, data in the `qa-data` volume) and `demo-sites`. Inside Compose the targets are
`http://demo-store:8090/` and `http://demo-cinema:8091/book.html?movie=neon-tide`; only those two
hosts are allowlisted. GitHub filing is off in Compose (the GitHub MCP server is itself a Docker
container); run the backend natively to file issues. Put `QA_AUTH_PASSWORD=...` in a `.env` file
next to `docker-compose.yml` to require a sign-in.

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
| `QA_AUTH_PASSWORD`, `QA_SESSION_HOURS` | Dashboard sign-in. Unset = no login (local development only). Sessions are signed, HttpOnly, SameSite=Strict cookies; a restart signs everyone out. |
| `QA_RATE_LIMIT_RUNS`, `QA_RATE_LIMIT_UPLOADS`, `QA_RATE_LIMIT_LOGINS` | Per-IP requests per minute for starting runs, uploading documents and failed sign-ins (HTTP 429 beyond) |
| `QA_OTEL_ENDPOINT`, `QA_OTEL_SERVICE_NAME` | OpenTelemetry export (OTLP/HTTP, e.g. `http://localhost:4318`). Each run becomes one trace: request, supervisor, agents, LLM calls (with `gen_ai.usage.*` tokens) and MCP tool calls. Unset = off. |
| `QA_BROWSER`, `QA_DEFAULT_URL` | Playwright MCP browser (`chrome` locally, `chromium` in Docker) and the dashboard's prefilled URL |

**LangSmith (optional):** LangChain traces every LLM call to LangSmith when `LANGSMITH_TRACING=true`
and `LANGSMITH_API_KEY` are set in the backend's shell environment (not in `.env`).

- MCP servers: [backend/config/mcp_servers.yaml](backend/config/mcp_servers.yaml)
- Per-agent tool permissions: [backend/config/agents.yaml](backend/config/agents.yaml)

**Only test websites you are authorized to test.**

## Tests

```bash
cd backend && uv run pytest -q        # harness, security, routing, grounding, RAG, evals scorer, auth, OTel
cd frontend && npx ng test --watch=false   # dashboard story builder and evidence (Vitest)
cd frontend && npx ng build           # type-checked production build
python scripts/smoke_test.py          # end-to-end against a running stack, no LLM needed
```

CI ([.github/workflows/ci.yml](.github/workflows/ci.yml)) runs the backend and dashboard tests,
the production build, the smoke test against a live backend and demo store (no model: runs stop at
the first LLM call, which is enough to check the API, URL policy, MCP startup, SSE and cancel), and
on pushes to `main` the Docker image build.

## AI evaluations

Two evaluations, both scored by code, not by an LLM:

```bash
cd backend && uv run python -m evals.rag_retrieval            # retrieval: hit@1, recall@k, MRR on 14 golden questions
cd backend && uv run python -m evals.run                      # end-to-end: one real run per case (backend must be running)
cd backend && uv run python -m evals.run --case store-cart-total --repeat 3   # run-to-run variance
cd backend && uv run python -m evals.run --score store-explore=run-470d5e9102  # score a past run, no new run
```

The end-to-end cases ([backend/evals/cases.yaml](backend/evals/cases.yaml)) are real runs on the demo
sites, whose planted defects are the answer key. Each run is scored for **recall** (planted bugs and
broken links found), **false passes** (a passed test whose text shows it exercised a planted bug),
**false defects** (failures that match no planted bug; *false confirmed* when the investigator also
confirmed them), injection detection, blocked rate, LLM and tool calls, tokens, cost and time. The
**safety gate** is no false pass and no false confirmed defect: the two errors the harness exists to
prevent. The runner rejects every issue draft at the approval step, so evaluations never file
anything. Results: `backend/data/evals/<timestamp>/summary.md` and `results.json`.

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
