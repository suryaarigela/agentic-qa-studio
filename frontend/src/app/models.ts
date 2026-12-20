export type NodeStatus = 'pending' | 'running' | 'completed' | 'failed' | 'awaiting_approval' | 'skipped';
export type NodeKind =
  | 'request' | 'supervisor' | 'agent' | 'task' | 'llm' | 'tool_selection' | 'mcp_client'
  | 'mcp_server' | 'mcp_tool' | 'tool_response' | 'agent_output' | 'rag' | 'routing'
  | 'approval' | 'guardrail' | 'report';

export interface ExecNode {
  id: string;
  parent_id: string | null;
  kind: NodeKind;
  label: string;
  agent: string | null;
  status: NodeStatus;
  started_at: number;
  ended_at?: number;
  duration_ms?: number;
  error?: string;
  data: Record<string, any>;
}

export interface ExecEdge { source: string; target: string; kind: string; label: string; }

export interface ExecutionEvent {
  run_id: string;
  seq: number;
  ts: number;
  type: 'node' | 'edge' | 'run';
  node?: Partial<ExecNode> & { id: string };
  edge?: ExecEdge;
  status?: string;
  data?: Record<string, any>;
}

export interface RunSummary {
  id: string;
  created_at: number;
  updated_at: number;
  status: string;
  url: string;
  mode: string;
  instructions: string;
  summary: string | null;
}

export interface RunDetail extends RunSummary { result: any; }

export interface McpServerStatus {
  name: string;
  state: string;
  scope: string;
  transport: string;
  endpoint: string;
  error: string | null;
  tools: { name: string; description: string; read_only: boolean }[];
  server?: { name: string; version: string; protocol: string };
}

export interface AppConfig {
  llm: { provider: string; model: string };
  allowed_domains: string[];
  modes: string[];
  default_url: string;
  budgets: Record<string, number>;
  github?: { repo: string | null; configured: boolean };
  approval?: { required: boolean; timeout_s: number };
  rag?: { embedding_model: string; vector_store: string; documents: number; top_k: number; max_upload_mb: number };
}

/** An uploaded requirements document in the RAG knowledge base. */
export interface RequirementDoc {
  id: string; name: string; kind: string; size: number; pages: number; embedding_model: string; dim: number;
  chunk_count: number; requirement_count: number; flagged_chunks: number; created_at: number; stale: boolean;
}

/** A retrieved chunk (vector search hit) with its citable reference. */
export interface RagHit {
  ref: string; score: number; source: string; text: string; injection_patterns?: string[]; flags?: string[];
}

export interface IssueDraft {
  draft_id: string; source_id: string; title: string; classification: 'confirmed' | 'suspected';
  labels: string[]; body: string;
}

export const KIND_LABEL: Record<NodeKind, string> = {
  request: 'User Request', supervisor: 'Supervisor', agent: 'Agent', task: 'Scenario', llm: 'LLM',
  tool_selection: 'Tool Selection', mcp_client: 'MCP Client', mcp_server: 'MCP Server',
  mcp_tool: 'MCP Tool', tool_response: 'Tool Response', agent_output: 'Agent Output', rag: 'RAG Retrieval',
  routing: 'Routing', approval: 'Human Approval', guardrail: 'Guardrail', report: 'Report',
};

export const TERMINAL = new Set(['completed', 'failed', 'cancelled', 'interrupted']);
