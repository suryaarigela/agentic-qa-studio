import { DatePipe } from '@angular/common';
import { Component, OnInit, inject, model, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatIconModule } from '@angular/material/icon';
import { MatTooltipModule } from '@angular/material/tooltip';
import { ApiService } from '../api.service';
import { RagHit, RequirementDoc } from '../models';
import { RagHits } from './rag-hits';

/** Requirements knowledge base: upload PDF/TXT/MD, pick documents for a run, try a retrieval query. */
@Component({
  selector: 'app-documents-panel',
  imports: [DatePipe, FormsModule, MatIconModule, MatTooltipModule, RagHits],
  template: `
    <div class="bar">
      <button class="upload" (click)="file.click()" [disabled]="busy()">
        <mat-icon>{{ busy() ? 'hourglass_top' : 'upload_file' }}</mat-icon>{{ busy() ? 'Indexing…' : 'Upload requirements' }}
      </button>
      <input #file type="file" accept=".pdf,.txt,.md,.markdown" hidden (change)="upload(file)">
      <span class="hint">PDF · TXT · MD</span>
    </div>
    @if (msg(); as m) { <div class="msg" [class.err]="m.err"><mat-icon>{{ m.err ? 'error' : 'check_circle' }}</mat-icon>{{ m.text }}</div> }

    @for (d of docs(); track d.id) {
      <label class="doc" [class.on]="isSelected(d.id)" [class.stale]="d.stale">
        <input type="checkbox" [checked]="isSelected(d.id)" [disabled]="d.stale" (change)="toggle(d.id)"
               [attr.aria-label]="'Use ' + d.name + ' for requirements-based testing'">
        <mat-icon class="ic">{{ d.kind === 'pdf' ? 'picture_as_pdf' : 'article' }}</mat-icon>
        <span class="meta">
          <span class="name" [matTooltip]="d.name">{{ d.name }}</span>
          <span class="sub">{{ d.requirement_count }} requirements · {{ d.chunk_count }} chunks
            @if (d.kind === 'pdf') { · {{ d.pages }} p. } · {{ d.created_at * 1000 | date: 'MMM d' }}</span>
          @if (d.stale) { <span class="sub warn">indexed with {{ d.embedding_model }}: re-upload to use</span> }
          @if (d.flagged_chunks) { <span class="sub warn"><mat-icon>shield</mat-icon>{{ d.flagged_chunks }} chunk(s) with instruction-like text</span> }
        </span>
        <button class="del" (click)="remove(d, $event)" [attr.aria-label]="'Delete ' + d.name" matTooltip="Delete document">
          <mat-icon>delete_outline</mat-icon>
        </button>
      </label>
    } @empty {
      <div class="empty">No documents yet. Upload a BRD or requirements list to enable requirements-based testing.</div>
    }

    @if (docs().length) {
      <div class="try">
        <input [(ngModel)]="query" placeholder="Try retrieval, e.g. child ticket price" (keyup.enter)="search()"
               aria-label="Test a retrieval query">
        <button (click)="search()" [disabled]="query.trim().length < 2" aria-label="Search requirements"><mat-icon>manage_search</mat-icon></button>
      </div>
      @if (hits(); as h) { <app-rag-hits [hits]="h" /> }
    }
  `,
  styles: [`
    :host { display: flex; flex-direction: column; gap: 8px; }
    .bar { display: flex; align-items: center; gap: 10px; }
    .upload { display: inline-flex; align-items: center; gap: 6px; padding: 7px 12px; border-radius: 10px; cursor: pointer;
      font: 600 12.5px Inter, sans-serif; color: #fde68a; background: rgba(251, 191, 36, .12); border: 1px solid rgba(251, 191, 36, .4); }
    .upload:hover:not(:disabled) { background: rgba(251, 191, 36, .2); }
    .upload mat-icon { font-size: 18px; width: 18px; height: 18px; }
    .hint { font-size: 11px; color: var(--muted); }
    .msg { display: flex; align-items: center; gap: 6px; font-size: 12px; color: #86efac; }
    .msg.err { color: #fca5a5; } .msg mat-icon { font-size: 16px; width: 16px; height: 16px; }
    .doc { display: flex; align-items: center; gap: 8px; padding: 8px 10px; border-radius: 11px; cursor: pointer;
      background: var(--card); border: 1px solid var(--line); }
    .doc.on { border-color: rgba(251, 191, 36, .55); background: rgba(251, 191, 36, .07); }
    .doc.stale { opacity: .6; }
    .doc input { accent-color: #f59e0b; width: 15px; height: 15px; }
    .ic { color: #fbbf24; font-size: 20px; width: 20px; height: 20px; }
    .meta { display: flex; flex-direction: column; min-width: 0; flex: 1; }
    .name { font-size: 12.5px; font-weight: 600; color: #eef1fb; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .sub { font-size: 11px; color: var(--muted); display: flex; align-items: center; gap: 3px; }
    .sub.warn { color: #fca5a5; } .sub mat-icon { font-size: 13px; width: 13px; height: 13px; }
    .del { background: none; border: 0; color: var(--muted); cursor: pointer; padding: 2px; border-radius: 6px; display: flex; }
    .del:hover { color: #fca5a5; background: rgba(239, 68, 68, .12); }
    .empty { font-size: 12px; color: var(--muted); line-height: 1.45; }
    .try { display: flex; gap: 6px; margin-top: 2px; }
    .try input { flex: 1; min-width: 0; padding: 7px 10px; border-radius: 9px; border: 1px solid var(--line-strong);
      background: rgba(0, 0, 0, .25); color: #eef1fb; font: 12.5px Inter, sans-serif; outline: none; }
    .try input:focus { border-color: rgba(251, 191, 36, .6); }
    .try button { display: flex; align-items: center; padding: 0 8px; border-radius: 9px; cursor: pointer; color: #fde68a;
      background: rgba(251, 191, 36, .12); border: 1px solid rgba(251, 191, 36, .4); }
    .try button:disabled { opacity: .45; cursor: default; }
  `],
})
export class DocumentsPanel implements OnInit {
  private api = inject(ApiService);
  /** Document ids used by a requirements-based run (two-way bound). */
  readonly selected = model<string[]>([]);
  readonly docs = signal<RequirementDoc[]>([]);
  readonly busy = signal(false);
  readonly msg = signal<{ text: string; err: boolean } | null>(null);
  readonly hits = signal<RagHit[] | null>(null);
  query = '';

  ngOnInit() { this.load(true); }

  load(selectAll = false) {
    this.api.documents().subscribe((d) => {
      this.docs.set(d);
      const usable = new Set(d.filter((x) => !x.stale).map((x) => x.id));
      const kept = this.selected().filter((id) => usable.has(id));
      this.selected.set(selectAll && !kept.length ? [...usable] : kept);
    });
  }

  isSelected(id: string) { return this.selected().includes(id); }
  toggle(id: string) {
    this.selected.update((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]));
  }

  upload(input: HTMLInputElement) {
    const f = input.files?.[0];
    input.value = '';
    if (!f) return;
    this.busy.set(true);
    this.msg.set(null);
    this.api.uploadDocument(f).subscribe({
      next: (d) => {
        this.busy.set(false);
        this.msg.set({ text: d.created ? `Indexed ${d.name}: ${d.requirement_count} requirements, ${d.chunk_count} chunks`
                                       : `${d.name} is already indexed`, err: false });
        if (!this.isSelected(d.id)) this.selected.update((s) => [...s, d.id]);
        this.load();
      },
      error: (e) => { this.busy.set(false); this.msg.set({ text: e.error?.detail ?? e.message, err: true }); },
    });
  }

  remove(d: RequirementDoc, ev: Event) {
    ev.preventDefault();
    ev.stopPropagation();
    if (!confirm(`Delete "${d.name}" and its embeddings?`)) return;
    this.api.deleteDocument(d.id).subscribe(() => {
      this.selected.update((s) => s.filter((x) => x !== d.id));
      this.hits.set(null);
      this.load();
    });
  }

  search() {
    const q = this.query.trim();
    if (q.length < 2) return;
    this.api.searchDocuments(q, this.selected()).subscribe({
      next: (h) => this.hits.set(h),
      error: (e) => this.msg.set({ text: e.error?.detail ?? e.message, err: true }),
    });
  }
}
