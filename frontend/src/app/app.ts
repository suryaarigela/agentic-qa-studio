import { DatePipe, DecimalPipe } from '@angular/common';
import { Component, OnDestroy, OnInit, computed, effect, inject, signal, untracked, viewChild } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatButtonToggleModule } from '@angular/material/button-toggle';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatSelectModule } from '@angular/material/select';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatTabsModule } from '@angular/material/tabs';

import { MatTooltipModule } from '@angular/material/tooltip';
import { ApiService } from './api.service';
import { ApprovalPanel } from './approval/approval-panel';
import { DocumentsPanel } from './documents/documents-panel';
import { ExecutionGraph } from './graph/execution-graph';
import { NodeInspector } from './inspector/node-inspector';
import { AppConfig, McpServerStatus, RunSummary } from './models';
import { ResultsPanel } from './results/results-panel';
import { RunStore } from './run-store';
import { EventTimeline } from './timeline/event-timeline';
import { STAGES, StageKey, StoryLine, buildStory, subtree } from './story/story';
import { StoryView } from './story/story-view';
import { Lightbox } from './evidence/lightbox';
import { Evidence } from './evidence/evidence';
import { ReportView } from './report/report-view';
import { Auth } from './auth/auth';
import { LoginGate } from './auth/login-gate';

/** Visual identity per agent (icon + accent colour) used across the dashboard. */
export const AGENT_META: Record<string, { icon: string; color: string }> = {
  supervisor: { icon: 'account_tree', color: '#a78bfa' },
  discovery: { icon: 'travel_explore', color: '#22d3ee' },
  planner: { icon: 'checklist', color: '#fbbf24' },
  executor: { icon: 'smart_toy', color: '#60a5fa' },
  investigator: { icon: 'bug_report', color: '#f472b6' },
  reporter: { icon: 'summarize', color: '#34d399' },
};

@Component({
  selector: 'app-root',
  imports: [
    DatePipe, DecimalPipe, FormsModule, MatButtonModule, MatButtonToggleModule, MatFormFieldModule, MatIconModule,
    MatInputModule, MatSelectModule, MatSlideToggleModule, MatTabsModule, MatTooltipModule,
    ExecutionGraph, NodeInspector, EventTimeline, ResultsPanel, ApprovalPanel, DocumentsPanel, StoryView, Lightbox, ReportView, LoginGate,
  ],
  templateUrl: './app.html',
  styleUrl: './app.scss',
})
export class App implements OnInit, OnDestroy {
  private api = inject(ApiService);
  readonly store = inject(RunStore);
  readonly ev = inject(Evidence);
  readonly auth = inject(Auth);
  private graph = viewChild(ExecutionGraph);

  readonly config = signal<AppConfig | null>(null);
  readonly servers = signal<McpServerStatus[]>([]);
  readonly history = signal<RunSummary[]>([]);
  readonly error = signal<string | null>(null);
  readonly starting = signal(false);
  readonly compact = signal(false);
  /** Centre view: plain-English overview (default) or the detailed execution graph. */
  readonly view = signal<'story' | 'graph'>('story');
  /** Stage the detailed graph is zoomed to (null = whole run). */
  readonly focus = signal<StageKey | null>(null);
  readonly focusTitle = computed(() => STAGES.find((s) => s.key === this.focus())?.title ?? '');
  readonly graphNodes = computed(() => {
    const all = this.store.nodeList();
    const key = this.focus();
    if (!key) return all;
    // Recomputed live so a stage that is still running keeps growing in the zoomed view.
    const stage = buildStory(all, this.store.status()).stages.find((s) => s.key === key);
    if (!stage?.roots.length) return all;
    if (stage.shallow) { const ids = new Set(stage.roots); return all.filter((n) => ids.has(n.id)); }
    return subtree(all, stage.roots);
  });
  /** Requirements documents selected for RAG (requirements mode). */
  readonly docIds = signal<string[]>([]);
  form = { url: 'http://127.0.0.1:8090/', instructions: 'Test the shopping cart on the products page: add two different products and verify the cart total.', mode: 'exploratory' };
  private poll?: ReturnType<typeof setInterval>;

  readonly activeAgents = computed(() =>
    this.store.nodeList().filter((n) => (n.kind === 'agent' || n.kind === 'supervisor') && n.status === 'running').map((n) => n.label));
  readonly agentStatus = computed(() => {
    const agents = ['supervisor', 'discovery', 'planner', 'executor', 'investigator', 'reporter'];
    const nodes = this.store.nodeList().filter((n) => n.kind === 'agent' || n.kind === 'supervisor');
    return agents.map((a) => {
      const mine = nodes.filter((n) => n.agent === a);
      const last = mine[mine.length - 1];
      return { name: a, status: last?.status ?? 'pending', runs: mine.length, ...AGENT_META[a] };
    });
  });

  constructor() {
    // A different run starts unzoomed.
    effect(() => { this.store.runId(); untracked(() => this.focus.set(null)); });
  }

  setView(v: 'story' | 'graph') { this.view.set(v); if (v === 'graph') setTimeout(() => this.graph()?.followLive(), 50); }
  zoomTo(key: StageKey, select?: string) { if (select) this.store.selectedId.set(select); this.focus.set(key); this.setView('graph'); }
  zoomToLine(l: StoryLine) { this.zoomTo(l.stage, l.nodeId); }

  ngOnInit() {
    this.api.config().subscribe((c) => { this.config.set(c); });
    this.refresh();
    this.poll = setInterval(() => this.refresh(), 5000);
  }
  ngOnDestroy() { clearInterval(this.poll); this.store.stop(); }

  refresh() {
    this.api.mcpServers().subscribe((s) => this.servers.set(s));
    this.api.runs().subscribe((r) => this.history.set(r));
  }

  start() {
    this.error.set(null);
    const reqMode = this.form.mode === 'requirements';
    if (reqMode && !this.docIds().length) {
      this.error.set('Requirements-based testing needs at least one selected requirements document.');
      return;
    }
    this.starting.set(true);
    this.api.startRun({ ...this.form, document_ids: reqMode ? this.docIds() : [] }).subscribe({
      next: ({ run_id }) => { this.starting.set(false); this.store.open(run_id); this.refresh(); },
      error: (e) => { this.starting.set(false); this.error.set(e.error?.detail ?? e.message); },
    });
  }

  open(r: RunSummary) { this.store.open(r.id); }
  control(action: 'pause' | 'resume' | 'cancel') {
    const id = this.store.runId();
    if (id) this.api.control(id, action).subscribe({ error: (e) => this.error.set(e.error?.detail ?? e.message) });
  }
  fit() { this.graph()?.fit(); }
  k(n: number) { return n >= 1000 ? (n / 1000).toFixed(1) + 'k' : String(n); }
  label(s: string) { return s.replace(/_/g, ' '); }
  host(url: string) { return url.replace(/^https?:\/\//, '').replace(/\/$/, ''); }
  statusText(s: string) {
    return ({ pending: 'Idle', running: 'Executing', completed: 'Done', failed: 'Failed',
      awaiting_approval: 'Awaiting approval', skipped: 'Not needed' } as Record<string, string>)[s] ?? s;
  }
  followLive() { this.graph()?.followLive(); }
}
