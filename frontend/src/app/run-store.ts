import { Injectable, computed, inject, signal } from '@angular/core';
import { Subscription } from 'rxjs';
import { ApiService } from './api.service';
import { ExecEdge, ExecNode, ExecutionEvent, RunDetail, TERMINAL } from './models';

/**
 * Event-sourced state for one run: the execution graph is rebuilt purely by
 * folding backend events, so live view, history and replay share one code path.
 */
@Injectable({ providedIn: 'root' })
export class RunStore {
  private api = inject(ApiService);
  private sub?: Subscription;
  private replayTimer?: ReturnType<typeof setTimeout>;

  readonly runId = signal<string | null>(null);
  readonly run = signal<RunDetail | null>(null);
  readonly status = signal<string>('idle');
  readonly nodes = signal<Record<string, ExecNode>>({});
  readonly edges = signal<ExecEdge[]>([]);
  readonly events = signal<ExecutionEvent[]>([]);
  readonly runData = signal<Record<string, any>>({});
  readonly selectedId = signal<string | null>(null);
  readonly replaying = signal(false);
  /** Ids of nodes that changed on the latest event (drives edge animations). */
  readonly pulse = signal<{ id: string; at: number } | null>(null);

  readonly selected = computed(() => {
    const id = this.selectedId();
    return id ? this.nodes()[id] ?? null : null;
  });
  readonly nodeList = computed(() => Object.values(this.nodes()));
  readonly isActive = computed(() => !this.replaying() && !TERMINAL.has(this.status()) && this.status() !== 'idle');
  readonly usage = computed(() => this.runData()['usage'] ?? this.liveUsage());
  readonly liveUsage = computed(() => {
    let llm = 0, tools = 0, tin = 0, tout = 0, cost = 0;
    for (const n of this.nodeList()) {
      if (n.kind === 'llm') {
        llm++;
        tin += n.data['tokens']?.input ?? 0;
        tout += n.data['tokens']?.output ?? 0;
        cost += n.data['cost_usd'] ?? 0;
      }
      if (n.kind === 'mcp_tool') tools++;
    }
    return { llm_calls: llm, tool_calls: tools, input_tokens: tin, output_tokens: tout, cost_usd: cost };
  });

  open(runId: string) {
    this.stop();
    this.reset(runId);
    this.refreshRun();
    this.sub = this.api.stream(runId).subscribe({
      next: (e) => this.apply(e),
      complete: () => this.refreshRun(),
    });
  }

  /** Replays persisted events with their original relative timing (compressed). */
  replay(speed = 4) {
    const id = this.runId();
    if (!id) return;
    this.api.events(id).subscribe((events) => {
      this.stop();
      this.reset(id, false);
      this.replaying.set(true);
      let i = 0;
      const step = () => {
        if (i >= events.length) { this.replaying.set(false); this.refreshRun(); return; }
        const e = events[i++];
        this.apply(e);
        const next = events[i];
        const gap = next ? Math.min(Math.max((next.ts - e.ts) / speed, 15), 1200) : 0;
        this.replayTimer = setTimeout(step, gap);
      };
      step();
    });
  }

  stop() {
    this.sub?.unsubscribe();
    this.sub = undefined;
    if (this.replayTimer) clearTimeout(this.replayTimer);
    this.replaying.set(false);
  }

  refreshRun() {
    const id = this.runId();
    if (id) this.api.run(id).subscribe((r) => { this.run.set(r); if (!this.replaying()) this.status.set(r.status); });
  }

  private reset(runId: string, clearRun = true) {
    this.runId.set(runId);
    if (clearRun) this.run.set(null);
    this.nodes.set({});
    this.edges.set([]);
    this.events.set([]);
    this.runData.set({});
    this.status.set('queued');
  }

  apply(e: ExecutionEvent) {
    this.events.update((l) => [...l, e]);
    if (e.type === 'node' && e.node) {
      const patch = e.node;
      this.nodes.update((m) => {
        const prev = m[patch.id];
        const merged: ExecNode = prev
          ? { ...prev, ...patch, data: { ...prev.data, ...(patch.data ?? {}) } }
          : ({ status: 'pending', data: {}, ...patch } as ExecNode);
        if (merged.ended_at && merged.duration_ms == null) merged.duration_ms = merged.ended_at - merged.started_at;
        return { ...m, [patch.id]: merged };
      });
      this.pulse.set({ id: patch.id, at: e.ts });
      if (!this.selectedId() && patch.kind === 'request') this.selectedId.set(patch.id);
    } else if (e.type === 'edge' && e.edge) {
      this.edges.update((l) => [...l, e.edge!]);
    } else if (e.type === 'run' && e.status) {
      this.status.set(e.status);
      if (e.data) this.runData.update((d) => ({ ...d, ...e.data }));
    }
  }
}
