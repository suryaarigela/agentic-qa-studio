import { describe, expect, it } from 'vitest';
import { ExecNode } from '../models';
import { collectShots } from './evidence';

let t = 0;
const n = (p: Partial<ExecNode> & { id: string; kind: ExecNode['kind'] }): ExecNode =>
  ({ parent_id: null, label: p.id, agent: 'executor', status: 'completed', started_at: ++t, ended_at: t, data: {}, ...p });

describe('collectShots', () => {
  it('labels each screenshot with its scenario, verdict and attempt, and drops duplicates', () => {
    t = 0;
    const list = [
      n({ id: 'ex', kind: 'agent' }),
      n({ id: 't1', kind: 'task', parent_id: 'ex', data: { scenario: { id: 'TC-1', title: 'Order total' }, verdict: 'blocked' } }),
      n({ id: 'c1', kind: 'mcp_client', parent_id: 't1' }),
      n({ id: 'r1', kind: 'tool_response', parent_id: 'c1', data: { screenshot: '/a.png' } }),
      n({ id: 't2', kind: 'task', parent_id: 'ex', data: { scenario: { id: 'TC-1', title: 'Order total' }, verdict: 'failed' } }),
      n({ id: 'c2', kind: 'mcp_client', parent_id: 't2' }),
      n({ id: 'r2', kind: 'tool_response', parent_id: 'c2', data: { screenshot: '/b.png' } }),
      n({ id: 'r3', kind: 'tool_response', parent_id: 'c2', data: { screenshot: '/b.png' } }),
      n({ id: 'd', kind: 'tool_response', agent: 'discovery', data: { screenshot: '/c.png' } }),
    ];
    const shots = collectShots(Object.fromEntries(list.map((x) => [x.id, x])));
    expect(shots.map((s) => s.url)).toEqual(['/a.png', '/b.png', '/c.png']);
    expect(shots[0]).toMatchObject({ scenarioId: 'TC-1', status: 'blocked', attempt: 1, attempts: 2, nodeId: 't1' });
    expect(shots[1]).toMatchObject({ status: 'failed', attempt: 2, nodeId: 't2' });
    expect(shots[2]).toMatchObject({ scenarioId: undefined, agent: 'discovery', nodeId: 'd' });
  });
});
