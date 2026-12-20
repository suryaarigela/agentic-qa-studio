import { DatePipe } from '@angular/common';
import { Component, HostListener, inject } from '@angular/core';
import { MatIconModule } from '@angular/material/icon';
import { RunStore } from '../run-store';
import { Evidence } from './evidence';

/** Full-screen screenshot viewer: ←/→ to browse, Esc to close. Rendered once at the app root. */
@Component({
  selector: 'app-lightbox',
  imports: [MatIconModule, DatePipe],
  template: `
    @if (ev.current(); as s) {
      <div class="backdrop" (click)="close()" role="dialog" aria-modal="true" aria-label="Screenshot viewer">
        <div class="frame" (click)="$event.stopPropagation()">
          <header>
            @if (s.scenarioId) { <span class="sid">{{ s.scenarioId }}</span> }
            <span class="title">{{ s.title ?? s.agent + ' screenshot' }}</span>
            @if (s.status) { <span class="pill tone-{{ s.status }}">{{ s.status }}</span> }
            @if (s.attempts && s.attempts > 1) { <span class="att">attempt {{ s.attempt }} of {{ s.attempts }}</span> }
            <span class="sp"></span>
            <span class="count">{{ (ev.open() ?? 0) + 1 }} / {{ ev.shots().length }}</span>
            <button class="ib" (click)="inGraph(s.nodeId)" title="Select this step in the inspector"><mat-icon>manage_search</mat-icon></button>
            <a class="ib" [href]="s.url" target="_blank" title="Open original"><mat-icon>open_in_new</mat-icon></a>
            <button class="ib" (click)="close()" title="Close (Esc)"><mat-icon>close</mat-icon></button>
          </header>
          <div class="stage">
            <button class="nav l" (click)="ev.step(-1)" aria-label="Previous screenshot"><mat-icon>chevron_left</mat-icon></button>
            <img [src]="s.url" [alt]="s.title ?? 'screenshot'">
            <button class="nav r" (click)="ev.step(1)" aria-label="Next screenshot"><mat-icon>chevron_right</mat-icon></button>
          </div>
          <footer>
            <span>Captured by the {{ s.agent }} agent{{ s.at ? ' at ' + (s.at | date: 'HH:mm:ss') : '' }}</span>
            <span class="sp"></span><span class="hint">← → browse · Esc close</span>
          </footer>
        </div>
      </div>
    }`,
  styles: [`
    .backdrop { position: fixed; inset: 0; z-index: 2100; background: rgba(3, 6, 16, .82); backdrop-filter: blur(6px);
      display: flex; align-items: center; justify-content: center; padding: 28px; }
    .frame { width: min(1200px, 100%); max-height: 100%; display: flex; flex-direction: column; border-radius: 16px; overflow: hidden;
      background: var(--panel); border: 1px solid var(--line-strong); box-shadow: 0 30px 80px rgba(0, 0, 0, .6); }
    header, footer { display: flex; align-items: center; gap: 10px; padding: 10px 14px; color: var(--text); font-size: 13px; }
    header { border-bottom: 1px solid var(--line); } footer { border-top: 1px solid var(--line); color: var(--muted); font-size: 12px; }
    .sid { font: 600 12px var(--mono); color: #c4b5fd; } .title { font-weight: 600; }
    .att, .count, .hint { color: var(--muted); font-size: 12px; } .sp { flex: 1; }
    .ib { display: inline-flex; border: 0; background: var(--card); color: var(--text); border-radius: 8px; padding: 5px; cursor: pointer; }
    .ib:hover { background: var(--card-hover); } .ib mat-icon { font-size: 18px; width: 18px; height: 18px; }
    .stage { position: relative; flex: 1; min-height: 0; display: flex; align-items: center; justify-content: center; background: #05080f; }
    img { max-width: 100%; max-height: calc(100vh - 170px); display: block; }
    .nav { position: absolute; top: 50%; transform: translateY(-50%); border: 0; width: 42px; height: 42px; border-radius: 50%;
      background: rgba(20, 30, 66, .85); color: #fff; cursor: pointer; display: flex; align-items: center; justify-content: center; }
    .nav:hover { background: var(--accent); } .nav.l { left: 12px; } .nav.r { right: 12px; }
  `],
})
export class Lightbox {
  protected ev = inject(Evidence);
  private store = inject(RunStore);

  close() { this.ev.open.set(null); }
  inGraph(id: string) { this.store.selectedId.set(id); this.close(); }

  @HostListener('document:keydown', ['$event'])
  key(e: KeyboardEvent) {
    if (this.ev.open() === null) return;
    if (e.key === 'Escape') this.close();
    else if (e.key === 'ArrowLeft') this.ev.step(-1);
    else if (e.key === 'ArrowRight') this.ev.step(1);
    else return;
    e.preventDefault();
  }
}
