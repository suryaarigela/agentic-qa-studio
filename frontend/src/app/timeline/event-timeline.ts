import { DecimalPipe } from '@angular/common';
import { Component, ElementRef, computed, effect, inject, viewChild } from '@angular/core';
import { KIND_LABEL, NodeKind } from '../models';
import { RunStore } from '../run-store';

interface Row { seq: number; t: number; kind: string; label: string; status: string; id?: string; agent?: string; detail?: string; }

@Component({
  selector: 'app-event-timeline',
  imports: [DecimalPipe],
  template: `
    <div class="rows" #scroller>
      @for (r of rows(); track r.seq) {
        <div class="row" [class.sel]="r.id === store.selectedId()" (click)="r.id && store.selectedId.set(r.id)">
          <span class="t">+{{ r.t / 1000 | number: '1.1-1' }}s</span>
          <span class="dot tone-{{ r.status }}"></span>
          <span class="k tone-{{ r.status }}">{{ r.kind }}</span>
          <span class="l">{{ r.label }}</span>
          @if (r.agent) { <span class="a">{{ r.agent }}</span> }
          @if (r.detail) { <span class="dt">{{ r.detail }}</span> }
        </div>
      } @empty { <p class="empty">Events will stream here when a run starts.</p> }
    </div>`,
  styles: [`
    :host { display: block; height: 100%; }
    .rows { height: 100%; overflow: auto; font-size: 12px; font-family: var(--mono); padding: 4px 0; }
    .row { display: flex; gap: 10px; align-items: center; padding: 4px 14px; cursor: pointer; white-space: nowrap;
      border-left: 2px solid transparent; color: #dfe5f7; }
    .row:nth-child(even) { background: rgba(255,255,255,.015); }
    .row:hover { background: rgba(139, 92, 246, .08); border-left-color: rgba(167, 139, 250, .5); }
    .row.sel { background: rgba(139, 92, 246, .16); border-left-color: #a78bfa; }
    .t { width: 64px; color: var(--faint); text-align: right; font-variant-numeric: tabular-nums; }
    .k { width: 104px; font-size: 10.5px; font-weight: 600; text-transform: uppercase; letter-spacing: .04em;
      color: color-mix(in srgb, var(--tone, #7c86a8) 80%, white); }
    .l { font-weight: 500; overflow: hidden; text-overflow: ellipsis; max-width: 400px; }
    .a { color: #c4b5fd; padding: 0 7px; border-radius: 6px; background: rgba(139, 92, 246, .14); font-size: 11px; }
    .dt { color: var(--muted); overflow: hidden; text-overflow: ellipsis; }
    .dot { width: 7px; height: 7px; }
    .empty { color: var(--muted); padding: 16px; font-family: Inter, system-ui; }
  `],
})
export class EventTimeline {
  readonly store = inject(RunStore);
  private scroller = viewChild<ElementRef<HTMLDivElement>>('scroller');

  readonly rows = computed<Row[]>(() => {
    const events = this.store.events();
    const nodes = this.store.nodes();
    const t0 = events[0]?.ts ?? 0;
    const out: Row[] = [];
    for (const e of events) {
      const t = e.ts - t0;
      if (e.type === 'node' && e.node) {
        const n = nodes[e.node.id];
        const isStart = !!e.node.kind;
        const status = e.node.status ?? n?.status ?? 'running';
        if (!isStart && !e.node.status) continue; // data-only updates
        out.push({ seq: e.seq, t, id: e.node.id, status,
          kind: KIND_LABEL[(n?.kind ?? e.node.kind) as NodeKind] ?? '',
          label: `${isStart ? '▶' : status === 'failed' ? '✖' : '■'} ${n?.label ?? e.node.label ?? e.node.id}`,
          agent: n?.agent ?? undefined,
          detail: e.node.error ?? (e.node.duration_ms != null ? `${(e.node.duration_ms / 1000).toFixed(2)}s` : undefined) });
      } else if (e.type === 'edge' && e.edge) {
        out.push({ seq: e.seq, t, status: 'edge', kind: 'Hand-off', label: `${e.edge.kind}: ${e.edge.label}`, id: e.edge.target });
      } else if (e.type === 'run') {
        out.push({ seq: e.seq, t, status: 'run', kind: 'Run', label: `status → ${e.status}`, detail: e.data?.['summary']?.slice?.(0, 120) });
      }
    }
    return out;
  });

  constructor() {
    effect(() => {
      this.rows();
      const el = this.scroller()?.nativeElement;
      if (el && el.scrollHeight - el.scrollTop - el.clientHeight < 80) queueMicrotask(() => (el.scrollTop = el.scrollHeight));
    });
  }
}
