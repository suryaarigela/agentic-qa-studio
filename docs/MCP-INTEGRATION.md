# MCP integration

No custom MCP servers are built; existing ones are reused.

| Server | Package | Status | Auth |
|---|---|---|---|
| Microsoft Playwright MCP | `@playwright/mcp@0.0.87` (npx, stdio) | ✅ integrated | none |
| GitHub MCP | official `ghcr.io/github/github-mcp-server:v2.3.0` (Docker, stdio, toolsets `repos,issues`) | ✅ integrated, enabled when `QA_GITHUB_TOKEN` + `QA_GITHUB_REPO` are set | fine-grained PAT, passed only to this server's process |
| Filesystem MCP | `@modelcontextprotocol/server-filesystem@2.4.3` (npx, stdio, shared) | ✅ integrated: report export | none; root = the run-artifacts folder |
| Fetch MCP | `mcp-server-fetch` (uvx) | optional | none |

Python side: `mcp==1.30.0` (pinned below 2.x because `langchain-mcp-adapters==0.3.2` requires `mcp<2`).

## Layers

```mermaid
flowchart TB
  A[Agent tool loop] -->|tool name + args chosen by LLM| GW
  subgraph GW[ToolGateway - per run]
    P1[Permission boundary<br/>agent allowlist, global deny] --> P2[Argument sanitization<br/>strip_args] --> P3[Argument guards<br/>URL allowlist + SSRF, filesystem path confinement,<br/>GitHub repo pinning, issue_write=create only] --> P4[Approval gate<br/>approval_required + human decision] --> C[call with timeout + bounded retries]
    C --> N[Normalize response<br/>save images, strip code, trim, wrap untrusted, injection scan]
  end
  C --> M[MCPConnection<br/>ClientSession]
  M -->|stdio / streamable_http / sse| S[(MCP server)]
  MM[MCPClientManager] -->|open/close, list_tools, load_mcp_tools| M
```

## Configuration ([`config/mcp_servers.yaml`](../backend/config/mcp_servers.yaml))

```yaml
servers:
  playwright:
    transport: stdio          # stdio | streamable_http | sse
    scope: run                # run = fresh process per test run (browser isolation); shared = app-wide
    command: npx
    args: ["-y", "@playwright/mcp@0.0.87", "--headless", "--isolated",
           "--allowed-origins=${QA_BROWSER_ALLOWED_ORIGINS}", ...]
    timeout_s: 45
    max_retries: 1
```

`${VAR}` is expanded from the environment and settings (`config_vars()`), so secrets never live in YAML;
the GitHub token is resolved from settings and handed only to the GitHub server's process, never
exported to the app environment (other MCP servers and the browser never see it). Adding a server requires
**only config**: add a block here and grant its tools to agents in `agents.yaml`, e.g.

```yaml
# mcp_servers.yaml (actual config)
  github:
    enabled_if: [QA_GITHUB_TOKEN, QA_GITHUB_REPO]   # disabled (shown as "not configured") otherwise
    transport: stdio
    scope: shared
    command: docker
    args: ["run", "-i", "--rm", "-e", "GITHUB_PERSONAL_ACCESS_TOKEN", "-e", "GITHUB_TOOLSETS=repos,issues",
           "ghcr.io/github/github-mcp-server:v2.3.0", "stdio"]
    env: { GITHUB_PERSONAL_ACCESS_TOKEN: "${QA_GITHUB_TOKEN}" }
# agents.yaml
  investigator:
    tools: ["github:search_code", "github:get_file_contents", "github:search_issues", ...]
approval_required: ["github:issue_write", "github:add_issue_comment"]
```

## Tool discovery & registration

1. On startup `MCPClientManager.serve()` connects every enabled server, runs `list_tools()` and
   records the catalog (`GET /api/mcp/servers`). Run-scoped servers are probed then closed.
2. Per run, `open_run_connections()` spawns run-scoped servers; `load_mcp_tools(session)`
   (langchain-mcp-adapters) converts each MCP tool to a LangChain tool (name, description, JSON schema).
3. `ToolGateway.tools_for(agent)` = discovered tools ∩ the agent's policy. Only those are passed
   to `llm.bind_tools()`, so the LLM selects tools dynamically from its own registered set.
4. Every invocation, whether LLM-selected or harness-initiated (`origin`), goes through
   `ToolGateway.invoke`, which emits `mcp_client → mcp_server → mcp_tool → tool_response` nodes.

## Lifecycle notes

- MCP/anyio contexts must be closed by the task that opened them: shared sessions live in a dedicated
  owner task; run-scoped sessions are opened and closed inside the run's task.
- Transport errors and timeouts are retried (`max_retries`, exponential backoff); tool-level errors
  (`isError`) are returned to the LLM so it can correct itself.
- Images in tool results (screenshots) are saved to `data/artifacts/<run>/` and replaced in the LLM
  context by a reference, which saves tokens.
