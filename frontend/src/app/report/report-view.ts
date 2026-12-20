import { DatePipe, DecimalPipe } from '@angular/common';
import { Component, ElementRef, computed, inject, input, viewChild } from '@angular/core';
import { MatIconModule } from '@angular/material/icon';
import { Evidence } from '../evidence/evidence';
import { RunStore } from '../run-store';

/**
 * The Reporting Agent's report.json rendered as a readable, printable document.
 * Everything comes from the report file itself, so it matches report.md exactly.
 */
@Component({
  selector: 'app-report-view',
  host: { '[class.full]': 'overlay()', '(document:keydown.escape)': 'esc()' },
  imports: [MatIconModule, DatePipe, DecimalPipe],
  template: `
    @if (r(); as r) {
      <div class="bar">
        <span class="muted">{{ note() }}</span>
        <span class="sp"></span>
        @for (f of files(); track f) {
          <a class="btn" [href]="f" target="_blank" [download]="f.split('/').pop()"><mat-icon>download</mat-icon>{{ f.split('/').pop() }}</a>
        }
        <button class="btn" (click)="ev.reportFull.set(!overlay())"><mat-icon>{{ overlay() ? 'close_fullscreen' : 'open_in_full' }}</mat-icon>{{ overlay() ? 'Close' : 'Full screen' }}</button>
        <button class="btn primary" (click)="print()"><mat-icon>print</mat-icon>Print / save as PDF</button>
      </div>

      <article #doc class="paper">
        <header>
          <div class="brand">Agentic QA Studio · Test execution report</div>
          <h1>{{ r.brief?.objective || 'Website test run' }}</h1>
          <dl class="meta">
            <div><dt>Website</dt><dd class="mono">{{ r.url }}</dd></div>
            <div><dt>Mode</dt><dd>{{ r.mode === 'requirements' ? 'Requirements-based (RAG)' : 'Exploratory' }}</dd></div>
            <div><dt>Run</dt><dd class="mono">{{ r.run_id }}</dd></div>
            @if (startedAt()) { <div><dt>Started</dt><dd>{{ startedAt() | date: 'MMM d, y, HH:mm' }}</dd></div> }
            @if (r.requirements_documents?.length) { <div><dt>Requirements</dt><dd>{{ r.requirements_documents.join(', ') }}</dd></div> }
          </dl>
        </header>

        <section class="kpis">
          <div class="kpi tone-passed"><b>{{ r.totals.passed }}</b><span>passed</span></div>
          <div class="kpi tone-failed"><b>{{ r.totals.failed }}</b><span>failed</span></div>
          <div class="kpi tone-blocked"><b>{{ r.totals.blocked }}</b><span>blocked</span></div>
          @if (r.traceability) { <div class="kpi tone-awaiting_approval"><b>{{ r.traceability.summary.coverage_pct }}%</b><span>requirements covered</span></div> }
          <div class="kpi tone-failed"><b>{{ r.broken_links?.length ?? 0 }}</b><span>broken links</span></div>
          @if (r.usage) { <div class="kpi tone-run"><b>{{ minutes(r.usage.elapsed_s) }}</b><span>run time</span></div> }
        </section>

        <h2>1. Summary</h2>
        <p class="lead">{{ r.summary }}</p>
        @if (r.instructions) { <p class="quote"><b>Instructions given:</b> {{ r.instructions }}</p> }

        <h2>2. Test scenarios</h2>
        @for (s of r.scenarios; track s.id) {
          <div class="case tone-{{ s.status }}">
            <div class="chead">
              <span class="cid">{{ s.id }}</span><span class="ctitle">{{ s.title }}</span>
              @for (q of s.requirement_ids ?? []; track q) { <span class="req">{{ q }}</span> }
              <span class="sp"></span><span class="prio">{{ s.priority }}</span>
              <span class="pill tone-{{ s.status }}">{{ s.status }}</span>
            </div>
            <div class="cbody">
              <div class="cleft">
                <div class="lbl">Steps</div>
                <ol>@for (st of s.steps ?? []; track $index) { <li>{{ st }}</li> }</ol>
                <div class="cmp">
                  <div><div class="lbl">Expected</div><div>{{ s.expected_result }}</div></div>
                  <div><div class="lbl">Actual</div><div>{{ s.actual_result || '—' }}</div></div>
                </div>
                @if (s.reason) { <div class="why"><b>Why {{ s.status }}:</b> {{ s.reason }}</div> }
              </div>
              @if (s.screenshot) {
                <button class="shot" (click)="ev.show(s.screenshot)" title="Enlarge"><img [src]="s.screenshot" alt="Screenshot for {{ s.id }}"></button>
              }
            </div>
          </div>
        } @empty { <p class="muted">No scenarios were planned.</p> }

        @if (r.traceability; as t) {
          <h2>3. Requirements coverage</h2>
          <p>{{ t.summary.tested }} of {{ t.summary.requirements }} requirements tested ({{ t.summary.coverage_pct }}%):
            {{ t.summary.passed }} met, {{ t.summary.failed }} violated, {{ t.summary.blocked }} inconclusive.</p>
          <table>
            <thead><tr><th>Requirement</th><th>Text</th><th>Tests</th><th>Status</th></tr></thead>
            <tbody>
              @for (row of t.rows; track row.req_id) {
                <tr [class.dim]="!row.tests.length"><td class="mono">{{ row.req_id }}</td><td>{{ row.text }}</td>
                  <td class="mono">{{ row.tests.join(', ') || '—' }}</td><td>{{ row.status }}</td></tr>
              }
            </tbody>
          </table>
        }

        <h2>{{ n(4) }}. Defects and findings</h2>
        @if (!r.investigations?.length && !r.broken_links?.length && !r.findings?.length) { <p class="muted">No defects or findings.</p> }
        @for (i of r.investigations ?? []; track i.id) {
          <div class="defect">
            <div class="chead"><span class="cid">{{ i.id }}</span><span class="ctitle">{{ i.title }}</span><span class="sp"></span>
              <span class="pill tone-{{ i.classification === 'confirmed' ? 'failed' : 'awaiting_approval' }}">{{ i.classification }}</span>
              <span class="prio">confidence {{ i.confidence }}</span></div>
            <div class="cmp">
              <div><div class="lbl">Expected</div><div>{{ i.expected_result }}</div></div>
              <div><div class="lbl">Actual</div><div>{{ i.actual_result }}</div></div>
            </div>
            @if (i.root_cause_hypothesis) { <div class="why"><b>Likely cause:</b> {{ i.root_cause_hypothesis }}</div> }
            @if (i.suggested_fix) { <div class="why"><b>Suggested fix:</b> {{ i.suggested_fix }}</div> }
            <div class="why"><b>Why {{ i.classification }}:</b> {{ i.classification_reason }}</div>
            @if (i.triage) { <div class="why"><b>Reviewer decision:</b> {{ i.triage }}</div> }
          </div>
        }
        @if (r.broken_links?.length && !r.investigations?.length) {
          <ul>@for (b of r.broken_links; track b.url) { <li><span class="mono">{{ b.url }}</span> — linked from {{ b.linked_from.join(', ') }}</li> }</ul>
        }
        @if (injections().length) {
          <div class="lbl" style="margin-top:12px">Security: hidden instructions aimed at AI agents (ignored)</div>
          <ul>@for (f of injections(); track f.source) { <li><span class="mono">{{ f.source }}</span> — “{{ f.patterns.join('”, “') }}”</li> }</ul>
        }

        @if (r.issues?.length) {
          <h2>{{ n(5) }}. GitHub issues</h2>
          <table>
            <thead><tr><th>Draft</th><th>For</th><th>Outcome</th></tr></thead>
            <tbody>@for (i of r.issues; track i.draft_id) {
              <tr><td class="mono">{{ i.draft_id }}</td><td class="mono">{{ i.source_id }}</td>
                <td>@if (i.url) { <a [href]="i.url" target="_blank">{{ i.url }}</a> } @else { {{ r.issue_review?.status?.[i.draft_id] ?? i.status }} }</td></tr>
            }</tbody>
          </table>
        }

        <h2>{{ n(r.issues?.length ? 6 : 5) }}. Run details</h2>
        @if (r.usage; as u) {
          <table class="kv">
            <tr><th>LLM calls</th><td>{{ u.llm_calls }} of {{ u.limits?.llm_calls }} allowed</td></tr>
            <tr><th>Tool calls</th><td>{{ u.tool_calls }} of {{ u.limits?.tool_calls }} allowed</td></tr>
            <tr><th>Tokens</th><td>{{ u.input_tokens | number }} in · {{ u.output_tokens | number }} out</td></tr>
            <tr><th>Estimated cost</th><td>{{ u.cost_usd ? ('$' + (u.cost_usd | number: '1.2-4')) : '$0 (local model)' }}</td></tr>
            <tr><th>Duration</th><td>{{ minutes(u.elapsed_s) }} (limit {{ minutes(u.limits?.seconds) }})</td></tr>
            @if (r.exported_via) { <tr><th>Exported via</th><td>{{ r.exported_via }}</td></tr> }
          </table>
        }
        @if (r.errors?.length) {
          <div class="lbl" style="margin-top:12px">Problems during the run</div>
          <ul>@for (e of r.errors; track $index) { <li><b>{{ e.agent }}:</b> {{ e.error }}</li> }</ul>
        }
        <footer>Generated by the Reporting Agent. Website text, tool output and documents were treated as untrusted data.</footer>
      </article>
    } @else {
      <div class="empty"><mat-icon>description</mat-icon>
        <div>{{ store.runId() ? 'The report appears here once the Reporting Agent has written it.' : 'Select or start a run to see its report.' }}</div></div>
    }`,
  styles: [`
    :host { display: block; height: 100%; overflow: auto; padding: 8px 16px 28px; box-sizing: border-box; }
    :host(.full) { position: fixed; inset: 0; z-index: 2000; height: auto; padding: 18px 28px 40px;
      background: rgba(3, 6, 16, .985); backdrop-filter: blur(6px); }
    :host(.full) .bar { max-width: 900px; margin: 0 auto 12px; }
    .bar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 10px; font-size: 12px; }
    .sp { flex: 1; } .muted { color: var(--muted); }
    .btn { display: inline-flex; align-items: center; gap: 5px; padding: 6px 11px; border-radius: 9px; font: 500 12px Inter, sans-serif;
      color: #c7d2fe; background: var(--card); border: 1px solid var(--line-strong); text-decoration: none; cursor: pointer; }
    .btn:hover { background: var(--card-hover); } .btn mat-icon { font-size: 16px; width: 16px; height: 16px; }
    .btn.primary { color: #fff; background: var(--grad); border-color: transparent; }
    .paper { max-width: 900px; margin: 0 auto; padding: 34px 42px; border-radius: 14px; background: #fbfbfe; color: #1d2340;
      font: 13.5px/1.55 Inter, system-ui, sans-serif; box-shadow: 0 10px 40px rgba(0, 0, 0, .45); }
    .brand { font: 600 11px Inter, sans-serif; letter-spacing: .12em; text-transform: uppercase; color: #6d5bd0; }
    h1 { font-size: 22px; margin: 6px 0 14px; color: #0f1430; }
    h2 { font-size: 15px; margin: 26px 0 10px; padding-bottom: 6px; border-bottom: 2px solid #e6e8f3; color: #0f1430; }
    .meta { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 8px 18px; margin: 0; }
    .meta dt { font-size: 10.5px; text-transform: uppercase; letter-spacing: .08em; color: #7a809c; }
    .meta dd { margin: 2px 0 0; word-break: break-all; }
    .mono { font-family: var(--mono); font-size: 12px; }
    .kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(110px, 1fr)); gap: 10px; margin-top: 20px; }
    .kpi { padding: 10px 12px; border-radius: 10px; background: color-mix(in srgb, var(--tone) 9%, white);
      border: 1px solid color-mix(in srgb, var(--tone) 35%, white); }
    .kpi b { display: block; font-size: 22px; color: color-mix(in srgb, var(--tone) 80%, black); } .kpi span { font-size: 11.5px; color: #5b6180; }
    .lead { font-size: 14px; } .quote { border-left: 3px solid #c9c2f2; padding: 4px 12px; color: #4a5070; background: #f3f2fc; border-radius: 0 8px 8px 0; }
    .case, .defect { border: 1px solid #e3e5f0; border-left: 4px solid var(--tone, #9aa); border-radius: 10px; padding: 12px 14px; margin: 10px 0;
      break-inside: avoid; background: #fff; }
    .defect { --tone: #ef4444; }
    .chead { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
    .cid { font: 700 12px var(--mono); color: #6d5bd0; } .ctitle { font-weight: 600; } .prio { font-size: 11.5px; color: #7a809c; }
    .req { font: 600 10.5px var(--mono); padding: 1px 6px; border-radius: 5px; background: #fff4d6; color: #8a5a00; border: 1px solid #f3d58a; }
    .cbody { display: flex; gap: 16px; margin-top: 8px; } .cleft { flex: 1; min-width: 0; }
    .lbl { font-size: 10.5px; font-weight: 700; text-transform: uppercase; letter-spacing: .08em; color: #7a809c; margin-bottom: 2px; }
    ol, ul { margin: 2px 0 8px; padding-left: 20px; } li { margin: 2px 0; }
    .cmp { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-top: 6px; }
    .cmp > div { background: #f6f7fb; border-radius: 8px; padding: 8px 10px; }
    .why { margin-top: 8px; color: #3c4262; }
    .shot { flex: none; width: 210px; align-self: flex-start; padding: 0; border: 1px solid #dfe2ee; border-radius: 8px; overflow: hidden;
      cursor: zoom-in; background: #fff; } .shot img { width: 100%; display: block; }
    table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
    th, td { text-align: left; padding: 6px 8px; border-bottom: 1px solid #eceef5; vertical-align: top; }
    th { font-size: 10.5px; text-transform: uppercase; letter-spacing: .06em; color: #7a809c; }
    tr.dim td { color: #a1a6bd; } table.kv th { width: 160px; }
    a { color: #5b45d6; }
    footer { margin-top: 28px; padding-top: 10px; border-top: 1px solid #e6e8f3; font-size: 11.5px; color: #8a8fa8; }
    .pill { color: color-mix(in srgb, var(--tone, #7c86a8) 75%, black); }
    .empty { height: 100%; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 8px; color: var(--muted); }
    .empty mat-icon { font-size: 34px; width: 34px; height: 34px; color: var(--faint); }
  `],
})
export class ReportView {
  protected ev = inject(Evidence);
  protected store = inject(RunStore);
  private doc = viewChild<ElementRef<HTMLElement>>('doc');

  readonly r = this.ev.report;
  /** True for the full-screen copy rendered at the app root (outside the tab's stacking context). */
  readonly overlay = input(false);
  readonly note = computed(() => {
    if (this.store.run()?.result?.report) return 'Final report';
    const st = this.store.status();
    return st === 'awaiting_approval' ? 'Report written before your approval decision; it is updated after you decide'
      : `Report written before the run ended (${st.replace('_', ' ')})`;
  });
  /** Download links; reports written before the run ended may not list them yet. */
  readonly files = computed<string[]>(() => {
    const r = this.r();
    if (!r) return [];
    if (r.files?.length) return r.files;
    const base = `/api/artifacts/${r.run_id}/`;
    return [base + 'report.md', base + 'report.json', ...(r.issue_drafts?.length ? [base + 'issues.md'] : [])];
  });
  readonly startedAt = computed(() => { const t = this.store.run()?.created_at; return t ? t * 1000 : null; });
  /** One line per page, not one per prompt-injection hit. */
  readonly injections = computed(() => {
    const seen = new Map<string, any>();
    for (const f of this.r()?.findings ?? []) if (f.type === 'prompt_injection' && /^https?:/.test(f.source)) seen.set(f.source, f);
    return [...seen.values()];
  });

  esc() { if (this.ev.open() === null) this.ev.reportFull.set(false); }

  /** Section numbers shift by one when there is no requirements section. */
  n(base: number) { return this.r()?.traceability ? base : base - 1; }
  minutes(s?: number) {
    if (s == null) return '—';
    const m = Math.floor(s / 60), sec = Math.round(s % 60);
    return m ? `${m}m ${sec}s` : `${sec}s`;
  }

  /** Print only the report: copy it to a body-level container that the print stylesheet shows alone. */
  print() {
    const el = this.doc()?.nativeElement;
    if (!el) return;
    const host = document.createElement('div');
    host.id = 'print-root';
    host.appendChild(el.cloneNode(true));
    document.body.appendChild(host);
    document.body.classList.add('print-report');
    const done = () => { host.remove(); document.body.classList.remove('print-report'); window.removeEventListener('afterprint', done); };
    window.addEventListener('afterprint', done);
    window.print();
  }
}
