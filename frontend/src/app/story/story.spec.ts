import { describe, expect, it } from 'vitest';
import { ExecNode } from '../models';
import { buildStory, subtree } from './story';

let clock = 1_000;
function node(p: Partial<ExecNode> & { id: string; kind: ExecNode['kind'] }): ExecNode {
  clock += 1_000;
  return { parent_id: null, label: p.id, agent: null, status: 'completed', started_at: clock, ended_at: clock + 500, data: {}, ...p };
}

/** A small but realistic run: discovery → planner (RAG) → executor (retry) → investigator → reporter → approval. */
function run(): ExecNode[] {
  clock = 1_000;
  return [
    node({ id: 'req', kind: 'request', data: { url: 'http://127.0.0.1:8091/book.html', mode: 'requirements', instructions: 'Check the total', requirement_documents: ['reqs.md'] } }),
    node({ id: 'sup', kind: 'supervisor', parent_id: 'req', agent: 'supervisor' }),
    node({ id: 'r1', kind: 'routing', parent_id: 'sup', agent: 'supervisor', data: { chosen: 'discovery', decided_by: 'policy', reason: 'first' } }),
    node({ id: 'disc', kind: 'agent', parent_id: 'r1', agent: 'discovery', label: 'Website Discovery Agent' }),
    node({ id: 'inj', kind: 'guardrail', parent_id: 'disc', agent: 'discovery', label: 'Prompt injection detected' }),
    node({ id: 'inj2', kind: 'guardrail', parent_id: 'disc', agent: 'discovery', label: 'Prompt injection detected' }),
    node({ id: 'disc-out', kind: 'agent_output', parent_id: 'disc', agent: 'discovery', data: { output: {
      pages: [{ url: 'http://x/book.html', title: 'Buy Tickets' }, { url: 'http://x/index.html', title: 'Home' }],
      broken_links: [{ url: 'http://x/theaters.html' }], features: ['Ticket form'] } } }),
    node({ id: 'plan', kind: 'agent', parent_id: 'sup', agent: 'planner', label: 'Test Planning Agent' }),
    node({ id: 'rag', kind: 'rag', parent_id: 'plan', agent: 'planner', label: 'RAG retrieval', data: { selected: ['REQ-PRC-04', 'REQ-CHK-03'] } }),
    node({ id: 'vs', kind: 'rag', parent_id: 'rag', agent: 'planner', label: 'Vector search: total' }),
    node({ id: 'plan-out', kind: 'agent_output', parent_id: 'plan', agent: 'planner', data: { output: {
      scenarios: [{ id: 'TC-1', title: 'Order total', requirements: ['REQ-PRC-04'] }], source: 'llm' } } }),
    node({ id: 'ex1', kind: 'agent', parent_id: 'sup', agent: 'executor', label: 'Test Execution Agent' }),
    node({ id: 't1a', kind: 'task', parent_id: 'ex1', agent: 'executor', status: 'skipped', data: { scenario: { id: 'TC-1', title: 'Order total' }, verdict: 'blocked', reason: 'step not done' } }),
    node({ id: 'r4', kind: 'routing', parent_id: 'sup', agent: 'supervisor', data: { chosen: 'executor', decided_by: 'policy-override', reason: '1 scenario(s) blocked: retry them' } }),
    node({ id: 'ex2', kind: 'agent', parent_id: 'sup', agent: 'executor', label: 'Test Execution Agent' }),
    node({ id: 't1b', kind: 'task', parent_id: 'ex2', agent: 'executor', data: { scenario: { id: 'TC-1', title: 'Order total' }, verdict: 'failed', actual_result: 'Total: $46.50' } }),
    node({ id: 'inv', kind: 'agent', parent_id: 'sup', agent: 'investigator', label: 'Defect Investigation Agent' }),
    node({ id: 'inv-out', kind: 'agent_output', parent_id: 'inv', agent: 'investigator', data: { output: { investigated: 2, confirmed: 1, suspected: 1 } } }),
    node({ id: 'rep', kind: 'agent', parent_id: 'sup', agent: 'reporter', label: 'Reporting Agent' }),
    node({ id: 'rep-out', kind: 'agent_output', parent_id: 'rep', agent: 'reporter', data: { output: {
      totals: { passed: 0, failed: 1, blocked: 0, total: 1 }, requirements_coverage: { requirements: 18, tested: 1 }, issue_drafts: 2 } } }),
    node({ id: 'appr', kind: 'approval', parent_id: 'sup', agent: 'reporter', status: 'awaiting_approval', ended_at: undefined, data: { drafts: [{}, {}], repo: 'me/sandbox' } }),
  ];
}

describe('buildStory', () => {
  it('summarises each stage in plain English', () => {
    const { stages } = buildStory(run(), 'awaiting_approval');
    const by = Object.fromEntries(stages.map((s) => [s.key, s]));
    expect(stages.map((s) => s.key)).toEqual(['request', 'discovery', 'planner', 'executor', 'investigator', 'approval', 'reporter']);
    expect(by['discovery'].line).toBe('Found 2 pages and 1 broken link');
    expect(by['planner'].line).toBe('Planned 1 test covering REQ-PRC-04');
    expect(by['planner'].meta).toContain('RAG: 2 requirements');
    // The retry replaced the blocked attempt: only the latest verdict counts.
    expect(by['executor'].line).toBe('1 failed');
    expect(by['executor'].meta).toContain('2 attempts');
    expect(by['investigator'].line).toBe('Checked 2 problems: 1 confirmed, 1 suspected');
    expect(by['approval'].status).toBe('awaiting_approval');
    expect(by['approval'].line).toBe('Waiting for you to approve 2 GitHub issue drafts');
    expect(by['reporter'].line).toBe('Report ready: 0 passed, 1 failed, 0 blocked');
  });

  it('tells the run as ordered feed lines, without raw internals', () => {
    const texts = buildStory(run(), 'awaiting_approval').lines.map((l) => l.text);
    expect(texts[0]).toBe('Started a requirements-based test of 127.0.0.1:8091 using reqs.md');
    // Prompt injection is reported once per run, not once per page read.
    expect(texts.filter((t) => t.includes('hidden instructions'))).toHaveLength(1);
    expect(texts).toContain('Broken link: theaters.html');
    expect(texts).toContain('Looked up 2 relevant requirements in the documents: REQ-PRC-04, REQ-CHK-03');
    expect(texts).toContain('Supervisor decided to retry the blocked test once more');
    expect(texts).toContain('TC-1 "Order total" FAILED: Total: $46.50');
    expect(texts.some((t) => t.includes('(retried below)'))).toBe(true);
    expect(texts.at(-1)).toBe('Paused: waiting for your approval to file 2 GitHub issues');
    // Fixed-order routing steps are not narrated.
    expect(texts.some((t) => t.includes('explore the site'))).toBe(false);
  });

  it('marks stages that never ran as skipped once the run has ended', () => {
    const nodes = run().filter((n) => !['inv', 'inv-out', 'appr'].includes(n.id));
    const by = Object.fromEntries(buildStory(nodes, 'completed').stages.map((s) => [s.key, s]));
    expect(by['investigator'].status).toBe('skipped');
    expect(by['approval'].status).toBe('skipped');
    // While the run is live, a stage that has not started yet is pending, not skipped.
    expect(buildStory(nodes, 'running').stages.find((s) => s.key === 'investigator')!.status).toBe('pending');
  });
});

describe('subtree', () => {
  it('returns a stage root and everything under it, nothing else', () => {
    const ids = subtree(run(), ['plan']).map((n) => n.id).sort();
    expect(ids).toEqual(['plan', 'plan-out', 'rag', 'vs']);
  });
});

describe('resumed runs', () => {
  it('tells the reader the run survived a backend restart', () => {
    const nodes = [...run(), node({ id: 'res', kind: 'guardrail', parent_id: 'req', agent: 'supervisor', label: 'Resumed after backend restart' })];
    const line = buildStory(nodes, 'running').lines.find((l) => l.nodeId === 'res');
    expect(line?.text).toContain('continued from its last saved checkpoint');
  });
});
