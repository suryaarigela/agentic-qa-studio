import { HttpClient } from '@angular/common/http';
import { Injectable, computed, effect, inject, signal } from '@angular/core';
import { ExecNode } from '../models';
import { RunStore } from '../run-store';

/** One screenshot, tied back to the test scenario (and attempt) that captured it. */
export interface Shot {
  url: string;
  nodeId: string;
  agent: string;
  at?: number;
  scenarioId?: string;
  title?: string;
  status?: string;
  attempt?: number;
  attempts?: number;
}

/**
 * Screenshots for a run, newest attempt last. Built from tool_response nodes so live runs,
 * history and replay all agree. A screenshot is labelled with its nearest `task` ancestor.
 */
export function collectShots(nodes: Record<string, ExecNode>): Shot[] {
  const list = Object.values(nodes).sort((a, b) => (a.started_at ?? 0) - (b.started_at ?? 0));
  const taskOf = (n: ExecNode): ExecNode | undefined => {
    let p = n.parent_id ? nodes[n.parent_id] : undefined;
    while (p && p.kind !== 'task') p = p.parent_id ? nodes[p.parent_id] : undefined;
    return p;
  };
  // Attempt numbers per scenario: a retry is a second task node with the same scenario id.
  const attemptsBy = new Map<string, string[]>();
  for (const t of list) {
    const sid = t.kind === 'task' ? t.data['scenario']?.id : undefined;
    if (sid) attemptsBy.set(sid, [...(attemptsBy.get(sid) ?? []), t.id]);
  }
  const seen = new Set<string>();
  const out: Shot[] = [];
  for (const n of list) {
    const url = n.kind === 'tool_response' ? (n.data['screenshot'] as string | undefined) : undefined;
    if (!url || seen.has(url)) continue;
    seen.add(url);
    const task = taskOf(n);
    const sc = task?.data['scenario'];
    const ids = sc?.id ? attemptsBy.get(sc.id) ?? [] : [];
    out.push({
      url, nodeId: task?.id ?? n.id, agent: n.agent ?? "unknown", at: n.started_at ?? undefined,
      scenarioId: sc?.id, title: sc?.title,
      status: task ? (task.data['verdict'] ?? (task.status === 'running' ? 'running' : task.status)) : undefined,
      attempt: task ? ids.indexOf(task.id) + 1 : undefined, attempts: ids.length || undefined,
    });
  }
  return out;
}

/** Shared run evidence: the report (final or pending) and the screenshot gallery + lightbox. */
@Injectable({ providedIn: 'root' })
export class Evidence {
  private store = inject(RunStore);
  private http = inject(HttpClient);

  /** Report written by the Reporting Agent before the run finished (e.g. while awaiting approval). */
  private readonly pendingReport = signal<any>(null);
  private readonly reportUrl = computed(() => {
    if (this.store.run()?.result?.report) return null;
    const outs = this.store.nodeList().filter((n) => n.kind === 'agent_output' && n.agent === 'reporter');
    const files: string[] = outs[outs.length - 1]?.data['output']?.files ?? [];
    return files.find((f) => f.endsWith('report.json')) ?? null;
  });
  readonly report = computed(() => this.store.run()?.result?.report ?? this.pendingReport());

  readonly shots = computed(() => collectShots(this.store.nodes()));
  /** Index into shots() of the screenshot open in the lightbox, or null. */
  readonly open = signal<number | null>(null);
  /** Report shown full screen (rendered once at the app root). */
  readonly reportFull = signal(false);
  readonly current = computed(() => {
    const i = this.open();
    return i === null ? null : this.shots()[i] ?? null;
  });

  constructor() {
    effect(() => {
      const url = this.reportUrl();
      this.pendingReport.set(null);
      if (url) this.http.get(url).subscribe({ next: (r) => this.pendingReport.set(r), error: () => {} });
    });
    effect(() => { this.store.runId(); this.open.set(null); this.reportFull.set(false); });
  }

  show(url: string) {
    const i = this.shots().findIndex((s) => s.url === url);
    this.open.set(i >= 0 ? i : null);
  }
  step(d: number) {
    const n = this.shots().length, i = this.open();
    if (i !== null && n) this.open.set((i + d + n) % n);
  }
}
