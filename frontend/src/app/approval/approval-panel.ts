import { Component, computed, effect, inject, signal } from '@angular/core';
import { MatIconModule } from '@angular/material/icon';
import { ApiService } from '../api.service';
import { IssueDraft } from '../models';
import { RunStore } from '../run-store';

/**
 * Human approval checkpoint. Shown while the backend run is paused at a LangGraph interrupt.
 * The reviewer triages the AI-found defects; only approved drafts may be filed as GitHub issues.
 */
@Component({
  selector: 'app-approval-panel',
  imports: [MatIconModule],
  template: `
    @if (node(); as n) {
      <section class="gate">
        <header>
          <div class="ico"><mat-icon>gavel</mat-icon></div>
          <div>
            <h3>Human approval required</h3>
            <p>{{ n.data['question'] }}</p>
          </div>
        </header>
        <div class="target">
          <mat-icon>{{ n.data['github'] ? 'cloud_upload' : 'fact_check' }}</mat-icon>
          @if (n.data['github']) { Approved drafts will be filed as issues in <b>{{ n.data['repo'] }}</b> }
          @else { GitHub MCP is not configured: your decision is recorded as triage only (nothing is published). }
        </div>
        <div class="drafts">
          @for (d of drafts(); track d.draft_id) {
            <div class="draft" [class.on]="picked().has(d.draft_id)">
              <label>
                <input type="checkbox" [checked]="picked().has(d.draft_id)" (change)="toggle(d.draft_id)" [disabled]="busy()">
                <span class="pill tone-{{ d.classification === 'confirmed' ? 'failed' : 'awaiting_approval' }}">{{ d.classification }}</span>
                <span class="title">{{ d.title }}</span>
              </label>
              <details><summary>Preview issue</summary><pre>{{ d.body }}</pre></details>
            </div>
          }
        </div>
        <div class="actions">
          <button class="btn approve" (click)="submit([...picked()])" [disabled]="busy()">
            <mat-icon>check_circle</mat-icon>Approve {{ picked().size }} selected
          </button>
          <button class="btn reject" (click)="submit([])" [disabled]="busy()"><mat-icon>block</mat-icon>Reject all</button>
        </div>
        @if (error()) { <div class="err">{{ error() }}</div> }
      </section>
    }`,
  styles: [`
    .gate { margin: 12px; padding: 14px; border-radius: 14px; border: 1px solid rgba(245, 158, 11, .55);
      background: linear-gradient(160deg, rgba(245, 158, 11, .16), rgba(20, 30, 66, .9) 60%);
      box-shadow: 0 0 0 1px rgba(245, 158, 11, .2), 0 0 26px rgba(245, 158, 11, .18); animation: glow 2s ease-in-out infinite; }
    @keyframes glow { 50% { box-shadow: 0 0 0 1px rgba(245, 158, 11, .35), 0 0 34px rgba(245, 158, 11, .3); } }
    header { display: flex; gap: 12px; align-items: flex-start; }
    .ico { width: 36px; height: 36px; border-radius: 10px; display: grid; place-items: center; flex: none;
      background: rgba(245, 158, 11, .22); border: 1px solid rgba(245, 158, 11, .5); }
    .ico mat-icon { color: #fbbf24; }
    h3 { margin: 0 0 2px; font-size: 15px; color: #fde68a; }
    p { margin: 0; color: #e6ebf7; font-size: 12.5px; line-height: 1.45; }
    .target { display: flex; gap: 8px; align-items: center; margin: 12px 0 10px; font-size: 12px; color: #cbd3ee;
      padding: 8px 10px; border-radius: 10px; background: rgba(7, 12, 31, .55); border: 1px solid var(--line); }
    .target mat-icon { font-size: 18px; width: 18px; height: 18px; color: #fbbf24; flex: none; }
    .drafts { display: flex; flex-direction: column; gap: 6px; max-height: 300px; overflow: auto; }
    .draft { padding: 8px 10px; border-radius: 10px; background: var(--card); border: 1px solid var(--line); }
    .draft.on { border-color: rgba(34, 197, 94, .55); background: color-mix(in srgb, #22c55e 8%, var(--card)); }
    label { display: flex; align-items: center; gap: 8px; cursor: pointer; font-size: 12.5px; }
    input { accent-color: #22c55e; width: 15px; height: 15px; flex: none; }
    .title { color: #eef1fb; font-weight: 500; }
    details { margin-top: 6px; } summary { cursor: pointer; color: var(--muted); font-size: 11.5px; }
    pre { white-space: pre-wrap; font-size: 11px; color: #c7d2fe; background: #070c1f; border: 1px solid var(--line);
      border-radius: 8px; padding: 8px; max-height: 200px; overflow: auto; margin: 6px 0 0; }
    .actions { display: flex; gap: 8px; margin-top: 12px; }
    .btn { flex: 1; display: inline-flex; align-items: center; justify-content: center; gap: 6px; height: 36px; border-radius: 10px;
      cursor: pointer; font: 700 12.5px Inter, system-ui, sans-serif; border: 1px solid transparent; }
    .btn mat-icon { font-size: 18px; width: 18px; height: 18px; }
    .btn:disabled { opacity: .55; cursor: progress; }
    .approve { color: #fff; background: linear-gradient(135deg, #16a34a, #059669); box-shadow: 0 4px 16px rgba(22, 163, 74, .35); }
    .reject { color: #fecaca; background: rgba(239, 68, 68, .14); border-color: rgba(239, 68, 68, .5); }
    .err { margin-top: 8px; color: #fecaca; font-size: 12px; }
  `],
})
export class ApprovalPanel {
  private api = inject(ApiService);
  private store = inject(RunStore);
  readonly busy = signal(false);
  readonly error = signal<string | null>(null);
  readonly picked = signal<Set<string>>(new Set());

  /** The pending approval checkpoint of the current live run (none during replay). */
  readonly node = computed(() => this.store.replaying() ? null :
    this.store.nodeList().find((n) => n.kind === 'approval' && n.status === 'awaiting_approval') ?? null);
  readonly drafts = computed<IssueDraft[]>(() => this.node()?.data['drafts'] ?? []);

  constructor() {
    // Pre-select confirmed defects; suspected ones need an explicit opt-in.
    effect(() => {
      const ds = this.drafts();
      this.picked.set(new Set(ds.filter((d) => d.classification === 'confirmed').map((d) => d.draft_id)));
      this.busy.set(false);
    });
  }

  toggle(id: string) {
    const s = new Set(this.picked());
    s.has(id) ? s.delete(id) : s.add(id);
    this.picked.set(s);
  }

  submit(ids: string[]) {
    const run = this.store.runId();
    if (!run) return;
    this.busy.set(true);
    this.error.set(null);
    this.api.decide(run, ids).subscribe({
      error: (e) => { this.busy.set(false); this.error.set(e.error?.detail ?? e.message); },
    });
  }
}
