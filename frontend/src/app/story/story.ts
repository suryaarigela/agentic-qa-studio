import { ExecNode, NodeStatus } from '../models';

/**
 * Plain-English "story" of a run, derived deterministically from execution nodes.
 *
 * No LLM is involved: every sentence is a template filled from event data, so it is
 * instant, free, identical on replay, and can never contradict what actually happened.
 */

export type StageKey = 'request' | 'discovery' | 'planner' | 'executor' | 'investigator' | 'approval' | 'reporter';
export type Tone = 'info' | 'good' | 'bad' | 'warn' | 'wait' | 'muted';

export interface Stage {
  key: StageKey;
  title: string;
  icon: string;
  status: NodeStatus;
  /** One-line plain-English summary of the stage, updated live. */
  line: string;
  /** Small secondary facts (counts, durations). */
  meta: string[];
  /** Root node ids of this stage, used to zoom the detailed graph to it. */
  roots: string[];
  /** Zoom shows only the roots themselves, not their whole subtree (the supervisor spine). */
  shallow?: boolean;
  duration_ms?: number;
}

export interface StoryLine {
  id: string;
  t: number;
  stage: StageKey;
  tone: Tone;
  icon: string;
  text: string;
  /** Node to select in the inspector when the line is clicked. */
  nodeId: string;
}

export const STAGES: { key: StageKey; title: string; icon: string }[] = [
  { key: 'request', title: 'Request', icon: 'flag' },
  { key: 'discovery', title: 'Explore', icon: 'travel_explore' },
  { key: 'planner', title: 'Plan', icon: 'checklist' },
  { key: 'executor', title: 'Test', icon: 'smart_toy' },
  { key: 'investigator', title: 'Investigate', icon: 'bug_report' },
  { key: 'approval', title: 'Approval', icon: 'how_to_reg' },
  { key: 'reporter', title: 'Report', icon: 'summarize' },
];

const TERMINAL_RUN = new Set(['completed', 'failed', 'cancelled', 'interrupted']);

const plural = (n: number, word: string, many = word + 's') => `${n} ${n === 1 ? word : many}`;
const clip = (s: string, n = 90) => (s.length > n ? s.slice(0, n - 1).trimEnd() + '…' : s);
const host = (url: string) => { try { return new URL(url).host; } catch { return url; } };
const path = (url: string) => { try { const u = new URL(url); return u.pathname.replace(/^\//, '') || u.host; } catch { return url; } };
const dur = (ms?: number) => ms == null ? '' : ms < 60_000 ? `${Math.round(ms / 1000)}s` : `${Math.floor(ms / 60_000)}m ${Math.round((ms % 60_000) / 1000)}s`;

function asList(v: unknown): any[] { return Array.isArray(v) ? v : []; }
function output(n?: ExecNode): Record<string, any> {
  const o = n?.data?.['output'];
  return o && typeof o === 'object' ? o : {};
}

/** Latest attempt per scenario id: retries replace earlier attempts. */
function latestTasks(nodes: ExecNode[]): ExecNode[] {
  const byScenario = new Map<string, ExecNode>();
  for (const n of nodes.filter((x) => x.kind === 'task').sort((a, b) => a.started_at - b.started_at)) {
    byScenario.set(n.data['scenario']?.id ?? n.label, n);
  }
  return [...byScenario.values()];
}

function verdict(n: ExecNode): 'passed' | 'failed' | 'blocked' | 'running' {
  if (n.status === 'running' || n.status === 'pending') return 'running';
  const v = n.data['verdict'];
  return v === 'passed' || v === 'failed' ? v : 'blocked';
}

function scenarioTitle(n: ExecNode): string {
  const s = n.data['scenario'];
  return s?.title ? `${s.id} "${clip(s.title, 60)}"` : n.label;
}

/** Status of a stage = status of its latest root node; skipped when the run ended without it. */
function stageStatus(roots: ExecNode[], runStatus: string): NodeStatus {
  if (!roots.length) return TERMINAL_RUN.has(runStatus) ? 'skipped' : 'pending';
  if (roots.some((r) => r.status === 'awaiting_approval')) return 'awaiting_approval';
  if (roots.some((r) => r.status === 'running')) return 'running';
  const last = roots[roots.length - 1];
  return last.status;
}

export function buildStory(all: ExecNode[], runStatus: string): { stages: Stage[]; lines: StoryLine[] } {
  const nodes = [...all].sort((a, b) => a.started_at - b.started_at);
  const agentRoots = (a: string) => nodes.filter((n) => n.kind === 'agent' && n.agent === a && !n.label.includes('publish'));
  const out = (a: string) => nodes.filter((n) => n.kind === 'agent_output' && n.agent === a).at(-1);
  const request = nodes.find((n) => n.kind === 'request');
  const approval = nodes.filter((n) => n.kind === 'approval').at(-1);
  const publish = nodes.filter((n) => n.kind === 'agent' && n.agent === 'reporter' && n.label.includes('publish')).at(-1);
  const tasks = latestTasks(nodes);
  const lines: StoryLine[] = [];
  const add = (n: ExecNode, stage: StageKey, tone: Tone, icon: string, text: string, t = n.ended_at ?? n.started_at, key = '') =>
    lines.push({ id: n.id + key, t, stage, tone, icon, text, nodeId: n.id });

  // ---------------------------------------------------------------- Request
  const stages: Stage[] = [];
  const reqStage: Stage = { ...STAGES[0], status: stageStatus(request ? [request] : [], runStatus), line: 'Waiting to start', meta: [], roots: [] };
  if (request) {
    const d = request.data;
    const docs = asList(d['requirement_documents']);
    const mode = d['mode'] === 'requirements' ? 'requirements-based' : 'exploratory';
    reqStage.line = `${mode === 'requirements-based' ? 'Check' : 'Explore'} ${host(d['url'] ?? '')}: ${clip(d['instructions'] || 'open-ended exploration', 80)}`;
    reqStage.meta = [mode, ...(docs.length ? [plural(docs.length, 'document')] : [])];
    reqStage.roots = [request.id, ...nodes.filter((n) => n.kind === 'supervisor' || n.kind === 'routing').map((n) => n.id)];
    reqStage.shallow = true;
    reqStage.status = request.status === 'running' ? 'completed' : request.status;
    add(request, 'request', 'info', 'flag',
      `Started a ${mode} test of ${host(d['url'] ?? '')}` + (docs.length ? ` using ${docs.join(', ')}` : ''), request.started_at);
  }
  stages.push(reqStage);

  // Supervisor decisions that were not a plain fixed-order step are worth telling.
  const DOING: Record<string, string> = {
    discovery: 'explore the site', planner: 'plan the tests', executor: 'run the tests', investigator: 'investigate the problems',
    reporter: 'write the report', request_approval: 'ask for your approval', finish: 'finish the run',
  };
  for (const r of nodes.filter((n) => n.kind === 'routing' && n.data['decided_by'] && n.data['decided_by'] !== 'policy')) {
    const chosen = String(r.data['chosen'] ?? '');
    const reason = String(r.data['reason'] ?? '');
    const text = r.data['decided_by'] === 'llm'
      ? `Supervisor (AI) decided to ${DOING[chosen] ?? chosen}: ${clip(reason, 110)}`
      : chosen === 'executor' && /blocked/.test(reason) ? 'Supervisor decided to retry the blocked test once more'
      : `Supervisor decided to ${DOING[chosen] ?? chosen} (safety rules overrode the AI's choice)`;
    add(r, 'request', 'info', 'alt_route', text);
  }

  // Backend restarts the run survived (resumed from its LangGraph checkpoint).
  for (const r of nodes.filter((n) => n.kind === 'guardrail' && n.label.startsWith('Resumed after backend restart'))) {
    add(r, 'request', 'warn', 'restart_alt',
      'The backend restarted; the run continued from its last saved checkpoint (the interrupted step runs again)', r.started_at);
  }

  // Hidden prompt injection: told once per run, not once per page read.
  const inj = nodes.filter((n) => n.kind === 'guardrail' && n.label.startsWith('Prompt injection'));
  if (inj.length) add(inj[0], 'discovery', 'warn', 'shield',
    `Found hidden instructions aimed at AI agents on the site; treated as untrusted and ignored (${plural(inj.length, 'time')})`);

  // ---------------------------------------------------------------- Discovery
  {
    const roots = agentRoots('discovery');
    const s: Stage = { ...STAGES[1], status: stageStatus(roots, runStatus), line: 'Not started', meta: [], roots: roots.map((r) => r.id) };
    const o = output(out('discovery'));
    const pages = asList(o['pages']);
    const broken = asList(o['broken_links']);
    if (s.status === 'running') {
      const visited = nodes.filter((n) => n.kind === 'mcp_tool' && n.agent === 'discovery' && n.label.includes('navigate')).length;
      s.line = `Exploring the site… ${plural(visited, 'page')} opened so far`;
    } else if (pages.length || o['summary']) {
      s.line = `Found ${plural(pages.length, 'page')}` + (broken.length ? ` and ${plural(broken.length, 'broken link')}` : ', no broken links');
      s.meta = asList(o['features']).slice(0, 3).map((f) => clip(String(f), 32));
    } else if (s.status === 'skipped') s.line = 'Not needed';
    roots.forEach((r) => { if (r.ended_at) s.duration_ms = (s.duration_ms ?? 0) + (r.duration_ms ?? r.ended_at - r.started_at); });
    stages.push(s);
    const on = out('discovery');
    if (on) {
      add(on, 'discovery', 'info', 'travel_explore',
        `Explored ${plural(pages.length, 'page')}: ${pages.slice(0, 4).map((p) => p.title || path(p.url)).join(', ')}`);
      if (broken.length) add(on, 'discovery', 'bad', 'link_off',
        `Broken ${broken.length === 1 ? 'link' : 'links'}: ${broken.map((b) => path(b.url)).join(', ')}`, on.ended_at ?? on.started_at, ':bl');
    }
  }

  // ---------------------------------------------------------------- Planner (+ RAG)
  {
    const roots = agentRoots('planner');
    const s: Stage = { ...STAGES[2], status: stageStatus(roots, runStatus), line: 'Not started', meta: [], roots: roots.map((r) => r.id) };
    const rag = nodes.find((n) => n.kind === 'rag' && n.agent === 'planner' && !n.label.startsWith('Vector search'));
    const o = output(out('planner'));
    const scen = asList(o['scenarios']);
    const selected = asList(rag?.data['selected']);
    if (rag) {
      if (rag.status === 'completed') add(rag, 'planner', 'info', 'menu_book',
        selected.length ? `Looked up ${plural(selected.length, 'relevant requirement')} in the documents: ${selected.slice(0, 5).join(', ')}${selected.length > 5 ? '…' : ''}`
          : 'Searched the requirements documents but found nothing relevant');
      s.meta.push(`RAG: ${plural(selected.length, 'requirement')}`);
    }
    if (s.status === 'running') s.line = rag && rag.status !== 'completed' ? 'Reading the requirements documents…' : 'Writing test scenarios…';
    else if (scen.length) {
      const reqs = [...new Set(scen.flatMap((x) => asList(x.requirements)))];
      s.line = `Planned ${plural(scen.length, 'test')}` + (reqs.length ? ` covering ${reqs.slice(0, 3).join(', ')}` : '');
      if (o['source'] === 'fallback') s.meta.push('safe fallback plan');
    } else if (s.status === 'skipped') s.line = 'Not needed';
    const validation = nodes.find((n) => n.kind === 'guardrail' && n.agent === 'planner' && n.label === 'Plan validation');
    if (validation?.data['source'] === 'fallback') add(validation, 'planner', 'warn', 'rule',
      'The model\'s test ideas did not match elements on the page, so a safe fallback test was used instead');
    const on = out('planner');
    if (on && scen.length) add(on, 'planner', 'info', 'checklist',
      `Planned ${plural(scen.length, 'test')}: ${scen.map((x) => `${x.id} "${clip(x.title, 50)}"`).join('; ')}`);
    stages.push(s);
  }

  // ---------------------------------------------------------------- Executor
  {
    const roots = agentRoots('executor');
    const s: Stage = { ...STAGES[3], status: stageStatus(roots, runStatus), line: 'Not started', meta: [], roots: roots.map((r) => r.id) };
    const count = { passed: 0, failed: 0, blocked: 0 };
    for (const t of tasks) { const v = verdict(t); if (v !== 'running') count[v]++; }
    const running = tasks.find((t) => verdict(t) === 'running');
    if (running) s.line = `Testing ${scenarioTitle(running)}…`;
    else if (tasks.length) s.line = [count.passed && `${count.passed} passed`, count.failed && `${count.failed} failed`, count.blocked && `${count.blocked} blocked`]
      .filter(Boolean).join(', ') || 'No results';
    else if (s.status === 'skipped') s.line = 'Not needed';
    if (roots.length > 1) s.meta.push(`${roots.length} attempts`);
    s.meta.push(`${plural(tasks.length, 'test')}`);
    stages.push(s);
    for (const t of nodes.filter((n) => n.kind === 'task')) {
      const v = verdict(t);
      if (v === 'running') { add(t, 'executor', 'info', 'play_arrow', `Testing ${scenarioTitle(t)} in the browser`, t.started_at); continue; }
      const actual = clip(String(t.data['actual_result'] ?? ''), 110);
      const retried = tasks.indexOf(t) < 0;
      const text = v === 'passed' ? `${scenarioTitle(t)} passed${actual ? ': ' + actual : ''}`
        : v === 'failed' ? `${scenarioTitle(t)} FAILED: ${actual || 'result did not match the expectation'}`
        : `${scenarioTitle(t)} could not be completed (blocked)${t.data['reason'] ? ': ' + clip(String(t.data['reason']), 100) : ''}`;
      add(t, 'executor', v === 'passed' ? 'good' : v === 'failed' ? 'bad' : 'muted',
        v === 'passed' ? 'check_circle' : v === 'failed' ? 'cancel' : 'block', retried ? `${text} (retried below)` : text);
    }
  }

  // ---------------------------------------------------------------- Investigator
  {
    const roots = agentRoots('investigator');
    const s: Stage = { ...STAGES[4], status: stageStatus(roots, runStatus), line: 'Only runs if something fails', meta: [], roots: roots.map((r) => r.id) };
    const o = output(out('investigator'));
    if (s.status === 'running') s.line = 'Looking for the likely cause of the problems…';
    else if (o['investigated'] != null) {
      s.line = `Checked ${plural(o['investigated'], 'problem')}: ${o['confirmed'] ?? 0} confirmed, ${o['suspected'] ?? 0} suspected`;
      const on = out('investigator')!;
      add(on, 'investigator', o['confirmed'] ? 'bad' : 'info', 'bug_report', s.line);
    } else if (s.status === 'skipped') s.line = 'Not needed: nothing failed';
    stages.push(s);
  }

  // ---------------------------------------------------------------- Approval
  {
    const s: Stage = { ...STAGES[5], status: approval ? approval.status : (TERMINAL_RUN.has(runStatus) ? 'skipped' : 'pending'),
      line: 'Only asked when there is something to file', meta: [], roots: [approval?.id, publish?.id].filter(Boolean) as string[] };
    if (approval) {
      const n = asList(approval.data['drafts']).length;
      if (approval.status === 'awaiting_approval') {
        s.line = `Waiting for you to approve ${plural(n, 'GitHub issue draft')}`;
        add(approval, 'approval', 'wait', 'pause_circle', `Paused: waiting for your approval to file ${plural(n, 'GitHub issue')}`, approval.started_at);
      } else {
        const ok = asList(approval.data['approved']).length;
        const decision = String(approval.data['decision'] ?? '');
        s.line = decision.startsWith('timed out') ? 'No decision in time: nothing was filed' : `You approved ${ok} of ${n}`;
        s.status = decision.startsWith('timed out') ? 'skipped' : 'completed';
        add(approval, 'approval', ok ? 'good' : 'muted', 'how_to_reg', s.line);
      }
      if (approval.data['repo']) s.meta.push(String(approval.data['repo']));
    } else if (s.status === 'skipped') s.line = 'Not needed: nothing to file';
    const created = Number(output(publish)['created'] ?? 0);
    if (publish?.status === 'completed' && created) {
      add(publish, 'approval', 'good', 'task_alt', `Filed ${plural(created, 'GitHub issue')} in ${approval?.data['repo'] ?? 'GitHub'}`);
      s.meta.push(`${plural(created, 'issue')} filed`);
    }
    stages.push(s);
  }

  // ---------------------------------------------------------------- Reporter
  {
    const roots = agentRoots('reporter');
    const s: Stage = { ...STAGES[6], status: stageStatus(roots, runStatus), line: 'Not started', meta: [], roots: roots.map((r) => r.id) };
    const o = output(out('reporter'));
    if (s.status === 'running') s.line = 'Writing the report…';
    else if (o['totals']) {
      const t = o['totals'];
      s.line = `Report ready: ${t.passed} passed, ${t.failed} failed, ${t['blocked'] ?? 0} blocked`;
      const cov = o['requirements_coverage'];
      if (cov?.requirements) s.meta.push(`${cov.tested}/${cov.requirements} requirements tested`);
      if (o['issue_drafts']) s.meta.push(plural(o['issue_drafts'], 'issue draft'));
      add(out('reporter')!, 'reporter', 'good', 'summarize', s.line + (cov?.requirements ? `; ${cov.tested} of ${cov.requirements} requirements tested` : ''));
    } else if (s.status === 'skipped') s.line = 'Not reached';
    stages.push(s);
  }

  // Failures of any step are always told, with the error.
  // Agent-level failures are told; single browser-tool errors are not (the agent retries them, and a test
  // that still cannot finish is already reported as blocked). They remain visible in the graph.
  for (const n of nodes.filter((x) => x.status === 'failed' && x.error && (x.kind === 'agent' || x.kind === 'supervisor'))) {
    const stage = (STAGES.find((s) => s.key === n.agent)?.key ?? 'request') as StageKey;
    const limit = /budget|limit|exhausted|timed? ?out/i.test(n.error!);
    add(n, stage, limit ? 'warn' : 'bad', limit ? 'speed' : 'error',
      limit ? `${n.label} stopped at a safety limit: ${clip(n.error!, 110)}` : `${n.label} failed: ${clip(n.error!, 120)}`,
      n.ended_at ?? n.started_at, ':err');
  }

  if (TERMINAL_RUN.has(runStatus) && request) {
    const end = Math.max(...nodes.map((n) => n.ended_at ?? n.started_at));
    const text = runStatus === 'completed' ? `Run finished in ${dur(end - request.started_at)}`
      : runStatus === 'cancelled' ? 'Run was cancelled' : runStatus === 'interrupted' ? 'Run was interrupted by a server restart' : 'Run failed';
    lines.push({ id: 'run-end', t: end + 1, stage: 'reporter', tone: runStatus === 'completed' ? 'good' : 'bad',
      icon: runStatus === 'completed' ? 'flag_circle' : 'error', text, nodeId: request.id });
  }

  lines.sort((a, b) => a.t - b.t);
  return { stages, lines };
}

/** Every node in the subtrees under the given roots (for zooming the graph to one stage). */
export function subtree(nodes: ExecNode[], roots: string[]): ExecNode[] {
  const children = new Map<string, ExecNode[]>();
  for (const n of nodes) if (n.parent_id) (children.get(n.parent_id) ?? children.set(n.parent_id, []).get(n.parent_id)!).push(n);
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const keep = new Set<string>();
  const walk = (id: string) => { if (keep.has(id)) return; keep.add(id); (children.get(id) ?? []).forEach((c) => walk(c.id)); };
  roots.forEach(walk);
  return [...keep].map((id) => byId.get(id)!).filter(Boolean);
}
