# Agents

All prompts live in [`app/agents/prompts.py`](../backend/app/agents/prompts.py); tool permissions in
[`config/agents.yaml`](../backend/config/agents.yaml). Each agent writes only its own state key
(context isolation) and receives a curated slice of upstream outputs (context selection).

| Agent | Reads from state | Writes | Registered tools | LLM usage |
|---|---|---|---|---|
| **Supervisor** | request, progress summary | `brief`, `next_agent`, `step` | none | `MissionBrief` (structured), `RouteDecision` when >1 route is valid |
| **Website Discovery** | `url`, `brief.focus_areas` | `discovery`, `findings` | `browser_navigate`, `browser_snapshot`, `browser_navigate_back` | tool loop (≤6 iterations) + `DiscoverySummary` |
| **Test Planning** | instructions, brief, compact page facts, broken links; in requirements mode the retrieved requirements | `plan` (+ `rag`, `findings`) | none (RAG retrieval is a deterministic step, not a tool) | `TestPlan` (structured, with `requirement_ids`) |
| **Test Execution** | `plan.scenarios` (or only blocked ones on retry) | `results`, `findings` | `browser_navigate`, `browser_snapshot`, `browser_click`, `browser_type`, `browser_select_option`, `browser_press_key` | tool loop per scenario (≤8) + `Verdict` judge |
| **Defect Investigation** | failed `results`, `discovery.broken_links` | `investigations` | `browser_navigate`, `browser_snapshot`, `browser_console_messages`, `browser_network_requests`; GitHub `search_code`, `get_file_contents`, `search_issues` (when configured) | GitHub tool loop (≤4) + `Investigation` (structured); classification is deterministic |
| **Reporting** | everything (read-only digest) | `report` (+ `issue_drafts`) | Filesystem `write_file`, `create_directory`; GitHub `search_issues`, `issue_write` (approval required) | executive summary |
| Human approval gate | `report.issue_drafts` | `issue_review` | none (calls `interrupt()`) | none: a person decides |
| `harness` profile | n/a | n/a | `browser_navigate`, `browser_snapshot`, `browser_take_screenshot` | none: deterministic evidence capture |

## Shared state (`QAState`)

```python
run_id, url, instructions, mode          # request
document_ids                              # requirements documents for RAG (requirements mode)
brief, discovery, plan, results, report   # one key per agent
rag                                       # planner: queries, retrieved passages, refs, requirement catalog
next_agent, step                          # orchestration
attempts: dict      (merge reducer)       # per-agent attempt counters -> retry policy
errors, findings: list (append reducer)   # failures and guardrail findings from any agent
budget_exhausted: bool
nodes: dict         (merge reducer)       # execution-graph ids (supervisor, last_route, <agent>_output)
```

Non-serializable runtime objects (tracer, MCP gateway, LLM, budgets) are injected through LangGraph's
`context_schema` (`RunContext`), not stored in state.

## Agent loop (runtime)

```mermaid
sequenceDiagram
  participant A as Agent node
  participant L as LLM
  participant H as Harness
  participant G as ToolGateway
  participant P as Playwright MCP
  A->>H: checkpoint (pause/cancel/budget)
  A->>L: messages (compacted to budget) + bound tools
  L-->>A: tool_calls
  loop each tool call
    A->>G: invoke(agent, tool, args)
    G->>G: permission, sanitize args, URL guard
    G->>P: call_tool (timeout + retries)
    P-->>G: text / image
    G-->>A: trimmed, wrapped <untrusted> output (+ injection flag)
  end
  L-->>A: final answer (no tool calls)
  A->>H: completion_check: all steps done?
  H-->>A: nudge (≤2) or accept
```

## Guardrails per agent

| Guardrail | Where | Effect |
|---|---|---|
| Bounded routing | Supervisor `allowed_next` | Can't execute without a plan; max 2 attempts per agent; step limit; budget → reporter |
| Snapshot grounding | Discovery | Pages/links/buttons/inputs parsed from real accessibility snapshots; the harness visits the start page and does a bounded same-origin crawl (≤6 pages) |
| Broken-link vs agent-mistake | Discovery | An error page is a *broken link* only if a real page links to it; URLs the LLM invented are dropped |
| Plan validation | Planner | Same-host URLs, max scenarios, unique ids, steps must reference UI elements that exist (on a discovered page, or quoted in a retrieved requirement: controls such as a checkout form only appear after an interaction); otherwise deterministic fallback plan |
| Citation validation | Planner | `requirement_ids` must be ids that were actually retrieved (normalised, e.g. `req-prc-2` = `REQ-PRC-02`); invented ids are removed, ids written only in the title/steps are linked, untraced scenarios are reported |
| Traceability auto-link | Planner | A scenario the model left uncited is linked to a *retrieved* requirement: first the one that states the scenario's exact expected value (e.g. `Total: $41.50` in an acceptance example), else the most similar one if cosine similarity ≥ `QA_RAG_AUTO_LINK_SCORE` (0.75). Shown as `≈` in the matrix, never as a model citation; fallback scenarios are never auto-linked |
| Target repair | ToolGateway | Targets written as names (`'Add Mouse to cart'`), `ref=e12`, `button:Name` or nested refs are resolved to a real snapshot ref deterministically (recorded as `target_repair`) |
| Completion check | Executor | If the LLM stops before performing all action steps it is told what's missing (≤2 nudges) |
| Step coverage | Executor | Every action step naming an element must have a successful interaction whose ref resolves to that element; otherwise `blocked` (agent mis-execution is not reported as an app defect) |
| Value-entry check | Executor | Each step that enters a value (`set … to 2`, `enter an email`, `select … in`) needs a successful `browser_type`/`browser_select_option`; otherwise `blocked` |
| Navigation check | Executor | A `browser_navigate` after the first interaction resets page state: `blocked` unless a step asks to navigate |
| Deviation check | Executor | Typing when no step asks for it → `blocked` |
| Evidence grounding | Executor | Values the judge cites (`$…`, `Items: n`) must appear on the final page, else `blocked` (hallucination guard) |
| Message grounding | Executor | Message-like sentences the judge quotes as the actual result (e.g. "Please enter your email address.") must appear on the final page, else `blocked` |
| Typing semantics | ToolGateway | `browser_type`'s `slowly` argument is stripped by policy: key-by-key typing does not clear the field ("0" + "1" → "10") |
| Expected-value assertion | Executor | If the plan's concrete expected values (`Total: $105.00`) are absent after all steps ran, a `passed` verdict becomes `failed` |
| Observation-first verdict | Executor | `Verdict` schema orders `actual_result → comparison → status`, so the judge copies evidence before deciding |
| Deterministic verdict fallback | Executor | If the judge cannot produce a valid verdict but the expected result has concrete values, the harness asserts them on the final page (`passed`/`failed`, recorded as an override); the step checks still apply |
| Structured output | All | Pydantic schema → one repair attempt (at temperature 0.4 if the first decode was aborted, e.g. a repetition loop) → deterministic fallback; shown as `validation` on the LLM node |

The planner must state **concrete expected values** (computed from page texts captured by discovery),
which turns vague expectations into checkable assertions. The quality of that oracle depends on the
model: a 3B model sometimes mis-computes totals; larger models do not. In requirements mode the
expected values are copied from the requirement text and its acceptance examples instead, which
removes most of that arithmetic risk.

Verdicts are `passed` / `failed` (app behaved incorrectly = potential defect) / `blocked` (could not be
executed or could not be verified). Blocked scenarios can be retried once if the supervisor chooses to.

## Defect investigation and human approval (Phase 2)

* **Classification is decided by the harness, not the LLM** ([`investigator.py`](../backend/app/agents/investigator.py)):
  `confirmed` needs machine-checkable evidence: a link returned 404, or an expected value is absent from the
  page after every step ran **and that value is stated by a trusted source** (the user's instructions or a
  retrieved requirement; the planner stores the requirements' values as `rag.anchor_values`). An expected
  value the planner wrote itself may be wrong (a 3B model once expected $55.00 for $80 + $25), so a
  mismatch against it is only `suspected`, as is anything resting on the AI judge alone.
  The LLM writes the root-cause hypothesis; its confidence is capped at `medium` for suspected defects
  or when no source code was inspected, and it may only cite files that GitHub tool results returned.
* **Evidence** is gathered with deterministic MCP calls (page reload, console errors, failed network
  requests) and, when the GitHub MCP server is configured, an LLM-driven code search pinned to one repo.
* **Issue drafts** are built by the reporter; website-derived text is sanitised (secrets redacted,
  `@mentions` neutralised, HTML escaped) because it is untrusted.
* **Approval gate** ([`approval.py`](../backend/app/agents/approval.py)): `request_approval` records the
  checkpoint, `publish_issues` calls LangGraph `interrupt()` first. The run pauses with its state
  checkpointed; the dashboard approval panel shows the drafts (confirmed ones pre-selected); the
  decision resumes the graph with `Command(resume=...)`. Only approved drafts reach
  `github:issue_write` (the gateway refuses it otherwise, allows only `method=create`, and checks for
  an open duplicate first). Without GitHub the decision is recorded as triage in the report.

## Requirements-based testing (RAG)

```mermaid
flowchart LR
  U[Upload PDF / TXT / MD] --> P[parse + requirement-aware chunking] --> E[embed<br/>nomic-embed-text] --> V[(SQLite + sqlite-vec)]
  Q[instructions + focus areas + discovered features] --> QS[up to 4 queries] --> S[top-k cosine search<br/>per query] --> M[merge: best score per chunk,<br/>score floor, context budget]
  V --> S
  M --> PL[Planner LLM<br/>cites requirement ids] --> CV[citation validation] --> EX[Executor] --> TR[traceability matrix<br/>in the report]
```

- **Ingestion** (`POST /api/documents`): identical files are detected by SHA-256 and not indexed twice;
  each document records the embedding model used, and documents from a different model are marked stale.
- **Retrieval** runs inside the Test Planning agent. Each query is its own `rag` node on the graph
  (query, hits, scores, sources); the parent node shows what was selected and what the budget dropped.
- **Planner prompt** (`PLANNER_REQUIREMENTS`): every scenario verifies retrieved requirements and copies
  expected values from the requirement text and its acceptance examples, instead of computing them.
- **Traceability** (`app/rag/traceability.py`): every requirement in the selected documents is listed
  with the test cases that verify it and a status: `passed`, `failed` (any failing test), `blocked`,
  `retrieved, not tested` or `not covered`. Issue drafts for failed scenarios quote the violated requirement.
