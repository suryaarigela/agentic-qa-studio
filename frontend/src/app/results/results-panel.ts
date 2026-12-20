import { Component, computed, inject } from '@angular/core';
import { MatIconModule } from '@angular/material/icon';
import { Evidence } from '../evidence/evidence';
import { RunStore } from '../run-store';

/** Test results, defects, guardrail findings, screenshots and report — live while running. */
@Component({
  selector: 'app-results-panel',
  imports: [MatIconModule],
  template: `
    @if (report(); as r) {
      <section class="summary">
        <h3><mat-icon>auto_awesome</mat-icon>Executive summary</h3>
        <p class="sum">{{ r.summary }}</p>
        <div class="totals">
          <div class="stat tone-passed"><b>{{ r.totals.passed }}</b><span>passed</span></div>
          <div class="stat tone-failed"><b>{{ r.totals.failed }}</b><span>failed</span></div>
          <div class="stat tone-blocked"><b>{{ r.totals.blocked }}</b><span>blocked</span></div>
          <span class="files">
            @for (f of r.files ?? []; track f) { <a class="file" [href]="f" target="_blank"><mat-icon>description</mat-icon>{{ f.split('/').pop() }}</a> }
          </span>
        </div>
      </section>
    }
    <h3><mat-icon>checklist</mat-icon>Test scenarios</h3>
    <table>
      <thead><tr><th>ID</th><th>Scenario</th>@if (traced()) { <th>Requirements</th> }<th>Priority</th><th>Status</th><th>Expected</th><th>Actual</th><th>Evidence</th></tr></thead>
      <tbody>
        @for (s of scenarios(); track s.id) {
          <tr (click)="select(s.nodeId)">
            <td class="id">{{ s.id }}</td><td>{{ s.title }}</td>
            @if (traced()) {
              <td>@for (r of s.requirement_ids ?? []; track r) { <span class="req">{{ r }}</span> } @empty { <span class="muted">untraced</span> }</td>
            }
            <td>{{ s.priority }}</td>
            <td><span class="pill tone-{{ s.status }}">{{ s.status }}</span></td>
            <td class="txt">{{ s.expected_result }}</td><td class="txt">{{ s.actual_result ?? '…' }}</td>
            <td>@if (s.screenshot) { <button class="thumb" (click)="zoom(s.screenshot, $event)" title="View screenshot"><img [src]="s.screenshot" alt="evidence"></button> }</td>
          </tr>
        } @empty { <tr><td [attr.colspan]="traced() ? 8 : 7" class="empty">No scenarios yet — the Test Planning Agent creates them after discovery.</td></tr> }
      </tbody>
    </table>
    @if (trace(); as t) {
      <h3><mat-icon>account_tree</mat-icon>Requirements traceability
        <span class="h3sub">{{ (report()?.requirements_documents ?? []).join(', ') }}</span></h3>
      <div class="cov">
        <div class="ring" [style.--p]="t.summary.coverage_pct"><b>{{ t.summary.coverage_pct }}%</b><span>coverage</span></div>
        <div class="covtxt">
          <div><b>{{ t.summary.tested }}</b> of <b>{{ t.summary.requirements }}</b> requirements tested</div>
          <div class="chips">
            <span class="pill tone-passed">{{ t.summary.passed }} met</span>
            <span class="pill tone-failed">{{ t.summary.failed }} violated</span>
            <span class="pill tone-blocked">{{ t.summary.blocked }} inconclusive</span>
          </div>
          @if (t.summary.auto_linked_tests?.length) { <div class="muted">≈ linked by embedding similarity: {{ t.summary.auto_linked_tests.join(', ') }}</div> }
          @if (t.summary.untraced_tests?.length) { <div class="muted">Untraced test cases: {{ t.summary.untraced_tests.join(', ') }}</div> }
        </div>
      </div>
      <table class="trace">
        <thead><tr><th>Requirement</th><th>Text</th><th>Source</th><th>Test cases</th><th>Status</th></tr></thead>
        <tbody>
          @for (r of t.rows; track r.req_id) {
            <tr [class.dim]="!r.tests.length">
              <td class="id req-id">{{ r.req_id }}</td><td class="txt">{{ r.text }}</td><td class="src">{{ r.source }}</td>
              <td class="id">@for (t of r.tests; track t) {
                <span [title]="r.auto_linked?.includes(t) ? 'Linked automatically by embedding similarity (not cited by the planner)' : 'Cited by the planner'">{{ t }}@if (r.auto_linked?.includes(t)) {≈}</span>@if (!$last) {, }
              } @empty { – }</td>
              <td><span class="pill tone-{{ traceTone(r.status) }}">{{ r.status }}</span></td>
            </tr>
          }
        </tbody>
      </table>
    }
    @if (investigations().length) {
      <h3><mat-icon>biotech</mat-icon>Defect investigation</h3>
      <div class="invs">
        @for (i of investigations(); track i.id) {
          <div class="inv tone-{{ i.classification === 'confirmed' ? 'failed' : 'awaiting_approval' }}" (click)="select(i.nodeId)">
            <div class="ihead">
              <span class="iid">{{ i.id }}</span>
              <span class="pill tone-{{ i.classification === 'confirmed' ? 'failed' : 'awaiting_approval' }}">{{ i.classification }}</span>
              <span class="conf">confidence: <b>{{ i.confidence }}</b></span>
              @if (i.triage) { <span class="pill tone-{{ i.triage.startsWith('accepted') ? 'passed' : 'skipped' }}">{{ i.triage }}</span> }
            </div>
            <div class="ititle">{{ i.title }}</div>
            <div class="cause"><mat-icon>psychology_alt</mat-icon>{{ i.root_cause_hypothesis }}</div>
            <div class="why">{{ i.classification_reason }}</div>
            @if (i.code_refs?.length) { <div class="why">Files: {{ i.code_refs.join(', ') }}</div> }
          </div>
        }
      </div>
    }
    @if (report()?.issues?.length) {
      <h3><mat-icon>bug_report</mat-icon>GitHub issues</h3>
      @for (i of report().issues; track i.draft_id) {
        <div class="finding issue tone-{{ i.status === 'created' ? 'passed' : i.status === 'rejected' ? 'skipped' : 'awaiting_approval' }}">
          <mat-icon>{{ i.status === 'created' ? 'task_alt' : i.status === 'rejected' ? 'block' : 'info' }}</mat-icon>
          <b>{{ i.draft_id }}</b>&nbsp;({{ i.source_id }}) — {{ i.status }}
          @if (i.url) { &nbsp;<a [href]="i.url" target="_blank">{{ i.url }}</a> }
        </div>
      }
    }
    @if (report()?.broken_links?.length) {
      <h3><mat-icon>link_off</mat-icon>Broken links</h3>
      @for (b of report().broken_links; track b.url) {
        <div class="finding broken"><mat-icon>link_off</mat-icon><b>{{ b.url }}</b>&nbsp;linked from {{ b.linked_from.join(', ') }}</div>
      }
    }
    @if (findings().length) {
      <h3><mat-icon>shield</mat-icon>Security / guardrail findings</h3>
      @for (f of findings(); track $index) {
        <div class="finding"><mat-icon>shield</mat-icon><b>{{ f.type }}</b>&nbsp;at {{ f.source }} — {{ f.patterns.join(', ') }}</div>
      }
    }
    @if (shots().length) {
      <h3><mat-icon>photo_library</mat-icon>Screenshots <span class="h3sub">{{ shots().length }} captured · click to enlarge</span></h3>
      <div class="shots">
        @for (s of shots(); track s.url) {
          <figure class="tone-{{ s.status ?? 'pending' }}" (click)="ev.show(s.url)" tabindex="0" (keydown.enter)="ev.show(s.url)">
            <div class="imgwrap"><img [src]="s.url" [alt]="s.title ?? 'screenshot'" loading="lazy"></div>
            <figcaption>
              <div class="cap1">@if (s.scenarioId) { <span class="sid">{{ s.scenarioId }}</span> }
                @if (s.status) { <span class="pill tone-{{ s.status }}">{{ s.status }}</span> }
                @if (s.attempts && s.attempts > 1) { <span class="muted">try {{ s.attempt }}/{{ s.attempts }}</span> }</div>
              <div class="cap2">{{ s.title ?? s.agent + ' screenshot' }}</div>
            </figcaption>
          </figure>
        }
      </div>
    }`,
  styles: [`
    :host { display: block; padding: 6px 16px 24px; overflow: auto; height: 100%; box-sizing: border-box; font-size: 13px; color: var(--text); }
    h3 { display: flex; align-items: center; gap: 8px; font-size: 13px; font-weight: 700; margin: 18px 0 10px; color: #eef1fb; }
    h3 mat-icon { font-size: 18px; width: 18px; height: 18px; color: #a78bfa; }
    table { width: 100%; border-collapse: separate; border-spacing: 0; border: 1px solid var(--line); border-radius: 12px; overflow: hidden; }
    th, td { text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--line); vertical-align: top; }
    tbody tr:last-child td { border-bottom: 0; }
    th { font-size: 10.5px; font-weight: 700; text-transform: uppercase; letter-spacing: .08em; color: var(--muted); background: var(--card); }
    tr { cursor: pointer; } tbody tr:hover { background: rgba(139, 92, 246, .08); }
    td.id { font-family: var(--mono); color: #c4b5fd; white-space: nowrap; }
    .txt { max-width: 280px; color: #cbd3ee; }
    td img { width: 96px; border: 1px solid var(--line-strong); border-radius: 6px; }
    .summary { margin-top: 10px; padding: 2px 16px 14px; border-radius: 14px; border: 1px solid rgba(139, 92, 246, .35);
      background: linear-gradient(135deg, rgba(99, 102, 241, .16), rgba(34, 211, 238, .06)); }
    .summary p { line-height: 1.55; color: #dfe5f7; margin: 0 0 12px; white-space: pre-line; }
    .totals { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
    .stat { display: flex; align-items: baseline; gap: 6px; padding: 6px 14px; border-radius: 10px;
      background: color-mix(in srgb, var(--tone) 14%, transparent); border: 1px solid color-mix(in srgb, var(--tone) 45%, transparent); }
    .stat b { font-size: 20px; font-weight: 800; color: color-mix(in srgb, var(--tone) 75%, white); }
    .stat span { color: var(--muted); font-size: 12px; }
    .files { margin-left: auto; display: flex; gap: 8px; }
    .file { display: inline-flex; align-items: center; gap: 4px; padding: 5px 10px; border-radius: 9px; text-decoration: none;
      color: #c7d2fe; background: var(--card); border: 1px solid var(--line-strong); font-size: 12px; }
    .file mat-icon { font-size: 16px; width: 16px; height: 16px; }
    .finding { display: flex; align-items: center; gap: 8px; padding: 8px 12px; border-radius: 10px; margin: 6px 0;
      background: rgba(245, 158, 11, .1); border: 1px solid rgba(245, 158, 11, .35); color: #fde68a; }
    .invs { display: flex; flex-direction: column; gap: 8px; }
    .inv { padding: 10px 12px; border-radius: 12px; cursor: pointer; background: var(--card);
      border: 1px solid color-mix(in srgb, var(--tone) 40%, transparent); border-left: 3px solid var(--tone); }
    .inv:hover { background: var(--card-hover); }
    .ihead { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
    .iid { font-family: var(--mono); color: #c4b5fd; } .conf { color: var(--muted); font-size: 12px; } .conf b { color: #eef1fb; }
    .ititle { font-weight: 600; margin: 6px 0 4px; color: #fff; }
    .cause { display: flex; gap: 6px; color: #dfe5f7; line-height: 1.45; }
    .cause mat-icon { font-size: 17px; width: 17px; height: 17px; color: #a78bfa; flex: none; margin-top: 1px; }
    .why { color: var(--muted); font-size: 12px; margin-top: 4px; }
    .finding.issue { background: color-mix(in srgb, var(--tone) 12%, transparent); border-color: color-mix(in srgb, var(--tone) 40%, transparent); color: #e6ebf7; }
    .finding.broken { background: rgba(239, 68, 68, .1); border-color: rgba(239, 68, 68, .4); color: #fecaca; }
    .finding mat-icon { font-size: 18px; width: 18px; height: 18px; flex: none; }
    .finding b { color: #fff; }
    .shots { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 12px; }
    figure { margin: 0; padding: 6px; border-radius: 12px; background: var(--card); cursor: zoom-in; transition: transform .15s, border-color .15s;
      border: 1px solid var(--line); border-top: 3px solid var(--tone); }
    figure:hover, figure:focus { transform: translateY(-2px); border-color: color-mix(in srgb, var(--tone) 60%, transparent); outline: none; }
    .imgwrap { height: 140px; overflow: hidden; border-radius: 8px; background: #05080f; }
    .imgwrap img { width: 100%; display: block; object-fit: cover; object-position: top; }
    figcaption { padding: 7px 2px 1px; } .cap1 { display: flex; gap: 6px; align-items: center; }
    .cap2 { font-size: 12px; color: #cbd3ee; margin-top: 4px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .sid { font: 600 11.5px var(--mono); color: #c4b5fd; }
    .thumb { border: 0; padding: 0; background: none; cursor: zoom-in; }
    .empty { color: var(--muted); text-align: center; padding: 18px; }
    .req { display: inline-block; margin: 0 4px 3px 0; padding: 1px 6px; border-radius: 6px; font: 600 11px var(--mono);
      color: #fcd34d; background: rgba(251, 191, 36, .12); border: 1px solid rgba(251, 191, 36, .3); white-space: nowrap; }
    .muted { color: var(--muted); font-size: 12px; }
    .h3sub { margin-left: 6px; font-weight: 500; font-size: 12px; color: var(--muted); }
    .cov { display: flex; align-items: center; gap: 16px; margin-bottom: 10px; padding: 10px 14px; border-radius: 14px;
      background: linear-gradient(135deg, rgba(245, 158, 11, .12), rgba(139, 92, 246, .06)); border: 1px solid rgba(251, 191, 36, .3); }
    .ring { --p: 0; width: 74px; height: 74px; border-radius: 50%; flex: none; display: flex; flex-direction: column;
      align-items: center; justify-content: center; position: relative;
      background: conic-gradient(#fbbf24 calc(var(--p) * 1%), rgba(255, 255, 255, .08) 0); }
    .ring::before { content: ''; position: absolute; inset: 7px; border-radius: 50%; background: var(--panel); }
    .ring b, .ring span { position: relative; } .ring b { font-size: 17px; color: #fde68a; } .ring span { font-size: 9.5px; color: var(--muted); }
    .covtxt { display: flex; flex-direction: column; gap: 6px; } .covtxt b { color: #fff; }
    .chips { display: flex; gap: 6px; flex-wrap: wrap; }
    table.trace tr { cursor: default; } tr.dim td { opacity: .55; }
    td.req-id { color: #fcd34d; } td.src { color: var(--muted); font-size: 12px; max-width: 200px; }
  `],
})
export class ResultsPanel {
  private store = inject(RunStore);
  protected ev = inject(Evidence);
  readonly report = this.ev.report;
  readonly shots = this.ev.shots;

  /** Built from live task nodes, so results appear as each scenario finishes. */
  readonly scenarios = computed(() => {
    const final = this.report()?.scenarios as any[] | undefined;
    const tasks = this.store.nodeList().filter((n) => n.kind === 'task');
    if (final?.length) {
      return final.map((s) => ({ ...s, nodeId: tasks.find((t) => t.data['scenario']?.id === s.id)?.id }));
    }
    // One row per scenario: a retry attempt replaces the earlier (blocked) attempt.
    const latest = new Map<string, any>();
    for (const t of tasks) latest.set(t.data['scenario']?.id ?? t.id, t);
    return [...latest.values()].map((t) => ({
      ...t.data['scenario'], nodeId: t.id, actual_result: t.data['actual_result'], screenshot: t.data['screenshot'],
      status: t.data['verdict'] ?? (t.status === 'running' ? 'running' : t.status),
    }));
  });

  /** Final investigations from the report, or live ones from investigator task nodes. */
  readonly investigations = computed<any[]>(() => {
    const tasks = this.store.nodeList().filter((n) => n.agent === 'investigator' && n.kind === 'task');
    const final = this.report()?.investigations as any[] | undefined;
    if (final?.length) return final.map((i) => ({ ...i, nodeId: tasks.find((t) => t.data['investigation']?.id === i.id)?.id }));
    return tasks.filter((t) => t.data['investigation']).map((t) => ({ ...t.data['investigation'], nodeId: t.id }));
  });

  readonly findings = computed(() => {
    const seen = new Map<string, any>();
    for (const n of this.store.nodeList()) {
      if (n.kind === 'guardrail' && n.data['patterns']) {
        const src = this.store.nodes()[this.store.nodes()[n.parent_id ?? '']?.parent_id ?? '']?.data['arguments']?.url ?? n.agent;
        seen.set(JSON.stringify(n.data['patterns']) + src, { type: 'prompt_injection', source: src ?? 'tool output', patterns: n.data['patterns'] });
      }
    }
    return [...seen.values()];
  });

  /** Requirements-to-test matrix (requirements mode only). */
  readonly trace = computed(() => this.report()?.traceability ?? null);
  readonly traced = computed(() => this.store.run()?.mode === 'requirements' || !!this.trace());

  traceTone(status: string) {
    return ({ passed: 'passed', failed: 'failed', blocked: 'blocked', planned: 'running' } as Record<string, string>)[status] ?? 'skipped';
  }

  zoom(url: string, e: Event) {
    e.stopPropagation();
    this.ev.show(url);
    if (this.ev.open() === null) window.open(url, '_blank');
  }

  select(id?: string) { if (id) this.store.selectedId.set(id); }
}
