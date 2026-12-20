import { DecimalPipe } from '@angular/common';
import { Component, input } from '@angular/core';
import { MatIconModule } from '@angular/material/icon';
import { MatTooltipModule } from '@angular/material/tooltip';
import { RagHit } from '../models';

/** Retrieved chunks with their citable reference, similarity score and source location. */
@Component({
  selector: 'app-rag-hits',
  imports: [DecimalPipe, MatIconModule, MatTooltipModule],
  template: `
    @for (h of hits(); track $index) {
      <div class="hit" [class.flagged]="flags(h).length">
        <div class="top">
          <span class="ref">{{ h.ref }}</span>
          <span class="bar" [matTooltip]="'cosine similarity ' + (h.score | number: '1.3-3')">
            <i [style.width.%]="h.score * 100"></i>
          </span>
          <span class="score">{{ h.score | number: '1.2-2' }}</span>
        </div>
        <div class="src"><mat-icon>description</mat-icon>{{ h.source }}</div>
        <div class="txt">{{ body(h.text) }}</div>
        @if (flags(h).length) {
          <div class="warn"><mat-icon>shield</mat-icon>Instruction-like text (treated as data): {{ flags(h).join(', ') }}</div>
        }
      </div>
    } @empty { <div class="none">No passages above the similarity threshold.</div> }
  `,
  styles: [`
    :host { display: flex; flex-direction: column; gap: 6px; }
    .hit { padding: 8px 10px; border-radius: 10px; background: rgba(251, 191, 36, .06); border: 1px solid rgba(251, 191, 36, .25); }
    .hit.flagged { border-color: rgba(239, 68, 68, .5); }
    .top { display: flex; align-items: center; gap: 8px; }
    .ref { font-family: var(--mono); font-size: 11.5px; font-weight: 700; color: #fcd34d; padding: 1px 7px; border-radius: 6px;
      background: rgba(251, 191, 36, .14); white-space: nowrap; }
    .bar { flex: 1; height: 5px; border-radius: 4px; background: rgba(255, 255, 255, .08); overflow: hidden; }
    .bar i { display: block; height: 100%; background: linear-gradient(90deg, #f59e0b, #fde047); }
    .score { font-family: var(--mono); font-size: 11px; color: var(--muted); }
    .src { display: flex; align-items: center; gap: 4px; font-size: 11px; color: var(--muted); margin: 5px 0 3px; }
    .src mat-icon { font-size: 13px; width: 13px; height: 13px; }
    .txt { font-size: 12px; line-height: 1.45; color: #dfe5f7; white-space: pre-line; }
    .warn { display: flex; align-items: center; gap: 4px; margin-top: 5px; font-size: 11px; color: #fca5a5; }
    .warn mat-icon { font-size: 14px; width: 14px; height: 14px; }
    .none { font-size: 12px; color: var(--muted); padding: 4px 2px; }
  `],
})
export class RagHits {
  readonly hits = input<RagHit[]>([]);
  flags(h: RagHit) { return h.injection_patterns ?? h.flags ?? []; }
  /** Drop the section-heading prefix line (already shown in the source). */
  body(text: string) { const i = text.indexOf('\n'); return i > 0 && i < 130 ? text.slice(i + 1) : text; }
}
