# Execution flow

## LangGraph workflow

```mermaid
stateDiagram-v2
  [*] --> supervisor
  supervisor --> discovery: no site map
  supervisor --> planner: discovery done
  supervisor --> executor: plan ready / retry blocked
  supervisor --> investigator: failed scenarios / broken links
  supervisor --> reporter: results ready / failure / budget
  supervisor --> request_approval: issue drafts need review
  request_approval --> publish_issues
  state publish_issues {
    [*] --> interrupt: run paused, state checkpointed
    interrupt --> file_approved: human decision (dashboard)
  }
  discovery --> supervisor
  planner --> supervisor
  executor --> supervisor
  investigator --> supervisor
  reporter --> supervisor
  publish_issues --> supervisor
  supervisor --> [*]: finish
```

`supervisor_node` computes the valid routes, asks the LLM when there is a choice, emits a
`routing` node (`decided_by: policy | llm | policy-override`), and sets `next_agent`; the
conditional edge `route()` dispatches. Agent exceptions are caught by `agent_node`, recorded in
`errors`/`attempts`, and the supervisor decides whether to retry or report.

## Execution events

Every step is a **span** with a stable id and `parent_id`. Spans emit patch events:

```json
{"run_id":"run-…","seq":42,"ts":1797097075694.9,"type":"node",
 "node":{"id":"mcp_tool-6a3a9ada","parent_id":"mcp_server-2da2acbe","kind":"mcp_tool",
         "label":"browser_click","agent":"executor","status":"running","started_at":…,
         "data":{"tool":"browser_click","arguments":{"target":"e14","element":"Add Keyboard"}}}}
{"run_id":"run-…","seq":43,"type":"node","node":{"id":"mcp_tool-6a3a9ada","status":"completed","duration_ms":571.2,"data":{"retries":[]}}}
{"run_id":"run-…","seq":90,"type":"edge","edge":{"source":"agent_output-…","target":"agent-…","kind":"handoff","label":"test plan"}}
{"run_id":"run-…","seq":200,"type":"run","status":"completed","data":{"usage":{…}}}
```

Node kinds: `request, supervisor, routing, agent, task, llm, tool_selection, mcp_client, mcp_server,
mcp_tool, tool_response, guardrail, agent_output, approval, rag`. In requirements mode the planner
emits a `RAG retrieval` node with one `Vector search` child per query.
Statuses: `pending, running, completed, failed, awaiting_approval, skipped`.

Hierarchy for one tool call:

```
Agent → LLM call #n → Selected <tool> → MCP Client → MCP Server · playwright → <tool>
                                                   ↘ Response · <tool> → (Guardrail)
Agent → Agent output ──handoff──▶ next Agent
```

## Streaming

```mermaid
sequenceDiagram
  participant T as Tracer/Span
  participant B as EventBus
  participant D as SQLite
  participant S as SSE endpoint
  participant U as Angular RunStore
  T->>B: emit(node patch)
  B->>D: insert (run_id, seq)
  B->>S: queue.put (live subscribers)
  U->>S: EventSource /api/runs/:id/stream (Last-Event-ID)
  S->>D: replay events after Last-Event-ID
  S-->>U: event: execution (persisted, then live)
  S-->>U: event: end (terminal run status)
```

The SSE handler subscribes **before** replaying, then de-duplicates by `seq`, so no event is lost
between replay and live. Payloads are clipped and redacted before persistence.

## Dashboard

The centre panel has two views over the same event stream:

- **Story** (default): a plain-English overview for people who don't need every step.
  `story/story.ts` → `buildStory(nodes, runStatus)` folds the execution nodes into seven stage cards
  (Request, Explore, Plan, Test, Investigate, Approval, Report) and an ordered feed of short sentences.
  The sentences are **templates filled from event data, not LLM output**: they are instant, free, identical
  on replay, and can't contradict the run. Only noteworthy facts are told: page and broken-link counts,
  requirements retrieved, plan source, each test verdict (latest attempt wins), supervisor decisions that
  were not a fixed-order step, prompt injection (once per run), approval waits and decisions, errors.
- **Graph**: the full execution hierarchy described below. Clicking a stage card (or a feed line's graph
  icon) opens the graph **zoomed to that stage**: `subtree(nodes, stage.roots)` keeps only the stage's
  agent nodes and their descendants (the Request stage shows only the supervisor spine). A banner shows
  "Showing only <stage> · n of N steps" with *Show everything* and *Back to story*. Clicking a feed line
  selects its node in the inspector.

```mermaid
flowchart LR
  E[SSE events] --> S[RunStore nodes]
  S --> B[buildStory] --> C[Stage cards + feed]
  S --> G[Execution graph]
  C -- click stage --> Z[subtree of stage roots] --> G
  C -- click line --> I[Node inspector]
```

- `RunStore.apply(event)` merges node patches into a `Record<id, ExecNode>` signal; edges and run status likewise.
- The **execution graph** renders the tree with dagre (hierarchy edges only; hand-offs are overlays).
  Status → colour (gray / blue / green / red / amber / muted). Running nodes get a double border; edges
  into running nodes march (animated dash offset); any event touching a node flashes its incoming edge.
  **Compact** hides MCP client/server/response nodes; **auto-follow** keeps the active node in view.
- **Inspector** shows the selected node's task, input (prompt preview), output, tool/server, arguments,
  results, screenshot, tokens, cost, timings, errors, retries, validation and parent/children.
- **Replay** fetches `/api/runs/:id/events` and re-applies them with compressed original timing.
- **Evidence** (`evidence/evidence.ts`): one shared service for the run's report and screenshots.
  `collectShots(nodes)` gathers screenshots from `tool_response` nodes and labels each with its nearest
  `task` ancestor (scenario id, verdict, attempt n of m). The **gallery** in Test results and the
  **lightbox** (←/→ to browse, Esc to close, jump to the step in the inspector) both read it.
- **Report** tab (`report/report-view.ts`): renders `report.json` as a document (summary, scenarios with
  steps, expected vs actual and screenshot, requirements coverage, defects, GitHub issues, usage), with
  downloads for `report.md` / `report.json` / `issues.md`, a full-screen mode, and *Print / save as PDF*
  (the report is cloned into a body-level `#print-root` that the print stylesheet shows alone). While a
  run waits for approval it shows the report the Reporting Agent has already written.
- **Pause / resume / cancel** call `/api/runs/:id/{action}`; agents honour them at the next checkpoint
  (cancel hard-stops after 5s), and unfinished nodes are settled as `skipped`.

## Human-in-the-loop (interrupt / resume)

`RunService._execute` loops on `graph.ainvoke`: when the result contains `__interrupt__`, the run
status becomes `awaiting_approval`, the payload is exposed at `GET /api/runs/{id}/approval`, and the
task waits for `POST /api/runs/{id}/approval {"approved": ["ISSUE-1", ...]}` (or the timeout, which
approves nothing). It then calls `graph.ainvoke(Command(resume=decision))` on the same thread id; the
checkpointer restores the state. Human wait time is excluded from the run's time budget, and Cancel
also works while waiting.

## Surviving a backend restart

Checkpoints are stored in SQLite (`data/checkpoints.db`, `AsyncSqliteSaver`), keyed by run id.

- **Shutdown** (Ctrl+C, redeploy): runs are stopped but their status and checkpoint are kept.
  A hard crash leaves the same state behind.
- **Startup**: `RunService.resume_unfinished()` finds runs still marked running / paused /
  awaiting approval and calls `graph.ainvoke(None)` on their thread, which continues from the last
  checkpoint. The step that was in progress runs again with a fresh browser session (a browser can't
  be checkpointed). A run that was waiting for approval asks again with the same drafts.
- **Bookkeeping**: `_restore()` settles the nodes the old process left open as *skipped*, adds a
  "Resumed after backend restart" node (shown in the Story feed), carries the LLM / tool-call counts
  over from the stored events so budgets still hold, and continues the event sequence numbers.
- **Limits**: a run is resumed at most `QA_MAX_RESUMES` times (default 2) to stop crash loops; runs
  without a checkpoint, or set `QA_RESUME_ON_STARTUP=false`, are marked *interrupted*. A finished
  run's checkpoints are deleted.
