import { DatePipe } from '@angular/common';
import { Component, ElementRef, computed, effect, inject, output, viewChild } from '@angular/core';
import { MatIconModule } from '@angular/material/icon';
import { MatTooltipModule } from '@angular/material/tooltip';
import { RunStore } from '../run-store';
import { Stage, StoryLine, buildStory } from './story';

const STATUS_TEXT: Record<string, string> = {
  pending: 'Waiting', running: 'In progress', completed: 'Done', failed: 'Failed',
  awaiting_approval: 'Needs you', skipped: 'Skipped',
};

/**
 * Overview of a run in plain English: one card per stage and a short live feed.
 * Detail is one click away: a card opens the execution graph zoomed to that stage,
 * a feed line opens the node in the inspector.
 */
@Component({
  selector: 'app-story-view',
  imports: [DatePipe, MatIconModule, MatTooltipModule],
  template: `
    @if (store.runId()) {
      <div class="stages">
        @for (s of story().stages; track s.key) {
          <button class="stage st-{{ s.status }}" (click)="openStage.emit(s)"
                  [matTooltip]="s.roots.length ? 'Show the detailed steps of this stage in the graph' : ''" [disabled]="!s.roots.length">
            <div class="head"><mat-icon>{{ s.icon }}</mat-icon><span class="title">{{ s.title }}</span></div>
            <span class="state"><i></i>{{ statusText(s.status) }}</span>
            <div class="line">{{ s.line }}</div>
            @if (s.meta.length) {
              <div class="meta">@for (m of s.meta; track m) { <span>{{ m }}</span> }</div>
            }
          </button>
        }
      </div>

      <div class="feedhead">
        <mat-icon>forum</mat-icon><span>What happened</span>
        <small>{{ story().lines.length }} updates · click a line for its details</small>
      </div>
      <div class="feed" #feed>
        @for (l of story().lines; track l.id) {
          <div class="item tone-{{ l.tone }}" [class.sel]="l.nodeId === store.selectedId()" (click)="store.selectedId.set(l.nodeId)">
            <span class="time">{{ l.t | date: 'HH:mm:ss' }}</span>
            <mat-icon class="ic">{{ l.icon }}</mat-icon>
            <span class="text">{{ l.text }}</span>
            <button class="go" (click)="$event.stopPropagation(); openLine(l)" matTooltip="Show in graph"><mat-icon>account_tree</mat-icon></button>
          </div>
        } @empty { <p class="empty">The story of the run will appear here as the agents work.</p> }
        @if (store.isActive() && story().lines.length) {
          <div class="item typing"><span class="time"></span><span class="dots"><i></i><i></i><i></i></span><span class="text">{{ nowDoing() }}</span></div>
        }
      </div>
    } @else {
      <div class="blank">
        <mat-icon>auto_stories</mat-icon>
        <p>Start a testing session or pick one from history.<br/>You will see what the agents are doing here, in plain English.</p>
      </div>
    }`,
  styles: [`
    :host { display: flex; flex-direction: column; height: 100%; min-height: 0; padding: 14px 16px 8px; gap: 12px; }
    .stages { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 14px; flex: none; }
    .stage {
      --c: #64748b; position: relative; min-width: 0; text-align: left; cursor: pointer;
      display: flex; flex-direction: column; gap: 5px; padding: 9px 9px 10px; border-radius: 12px; font: inherit; color: #e6ebff;
      background: linear-gradient(180deg, color-mix(in srgb, var(--c) 14%, transparent), rgba(16, 24, 58, .55));
      border: 1px solid color-mix(in srgb, var(--c) 55%, transparent); transition: transform .12s, box-shadow .12s;
    }
    /* Flow arrow between cards. */
    .stage:not(:last-child)::after { content: ''; position: absolute; right: -11px; top: 22px; border: 5px solid transparent;
      border-left: 7px solid rgba(148, 163, 255, .35); }
    .stage:hover:not([disabled]) { transform: translateY(-2px); box-shadow: 0 8px 22px color-mix(in srgb, var(--c) 25%, transparent); }
    .stage[disabled] { cursor: default; }
    .st-running { --c: #3b82f6; animation: breathe 1.6s ease-in-out infinite; }
    .st-completed { --c: #22c55e; }
    .st-failed { --c: #ef4444; }
    .st-awaiting_approval { --c: #f59e0b; animation: breathe 1.6s ease-in-out infinite; }
    .st-skipped { --c: #475569; opacity: .6; }
    @keyframes breathe { 0%, 100% { box-shadow: 0 0 0 0 color-mix(in srgb, var(--c) 0%, transparent); }
      50% { box-shadow: 0 0 18px 2px color-mix(in srgb, var(--c) 45%, transparent); } }
    .head { display: flex; align-items: center; gap: 5px; min-width: 0; }
    .head mat-icon { flex: none; font-size: 17px; width: 17px; height: 17px; color: color-mix(in srgb, var(--c) 75%, white); }
    .title { font-weight: 700; font-size: 12.5px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .state { display: inline-flex; align-items: center; gap: 5px; font: 600 9.5px var(--mono); text-transform: uppercase; letter-spacing: .06em;
      white-space: nowrap; color: color-mix(in srgb, var(--c) 70%, white); }
    .state i { width: 6px; height: 6px; border-radius: 50%; background: var(--c); box-shadow: 0 0 6px var(--c); }
    .line { font-size: 11.5px; line-height: 1.35; color: #d5dcf5; display: -webkit-box; -webkit-line-clamp: 4; -webkit-box-orient: vertical; overflow: hidden; }
    .meta { display: flex; flex-wrap: wrap; gap: 3px; margin-top: auto; }
    .meta span { max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
      font: 500 9.5px var(--mono); color: var(--muted); padding: 1px 5px; border-radius: 5px; background: rgba(255,255,255,.05); }
    .drill { position: absolute; right: 7px; top: 8px; color: var(--faint); }
    .drill mat-icon { font-size: 15px; width: 15px; height: 15px; }
    .stage:hover .drill { color: #c4b5fd; }

    .feedhead { display: flex; align-items: center; gap: 8px; flex: none; font-size: 11.5px; font-weight: 700; letter-spacing: .1em;
      text-transform: uppercase; color: #b9c2e3; }
    .feedhead mat-icon { font-size: 18px; width: 18px; height: 18px; color: #a78bfa; }
    .feedhead small { margin-left: auto; font-weight: 500; letter-spacing: 0; text-transform: none; color: var(--faint); }
    .feed { flex: 1; min-height: 0; overflow: auto; border: 1px solid var(--line); border-radius: 12px; background: rgba(8, 12, 32, .5); padding: 6px 0; }
    .item { --c: #94a3b8; display: flex; align-items: flex-start; gap: 10px; padding: 7px 12px; cursor: pointer; border-left: 3px solid transparent; }
    .item:hover { background: rgba(139, 92, 246, .07); }
    .item.sel { background: rgba(139, 92, 246, .14); border-left-color: #a78bfa; }
    .time { flex: none; width: 58px; font: 500 11px var(--mono); color: var(--faint); padding-top: 2px; }
    .ic { flex: none; font-size: 18px; width: 18px; height: 18px; color: var(--c); }
    .text { flex: 1; font-size: 13px; line-height: 1.45; color: #e2e8fb; }
    .tone-good { --c: #4ade80; } .tone-bad { --c: #f87171; } .tone-warn { --c: #fbbf24; } .tone-wait { --c: #fbbf24; }
    .tone-info { --c: #93c5fd; } .tone-muted { --c: #94a3b8; }
    .tone-bad .text { color: #fecaca; } .tone-wait .text { color: #fde68a; font-weight: 600; }
    .go { flex: none; opacity: 0; border: 0; background: none; color: var(--muted); cursor: pointer; padding: 0; }
    .go mat-icon { font-size: 16px; width: 16px; height: 16px; }
    .item:hover .go { opacity: 1; } .go:hover { color: #c4b5fd; }
    .typing { cursor: default; } .typing:hover { background: none; }
    .typing .text { color: var(--muted); font-style: italic; }
    .dots { display: flex; gap: 3px; width: 18px; padding-top: 7px; }
    .dots i { width: 4px; height: 4px; border-radius: 50%; background: #60a5fa; animation: blink 1.2s infinite; }
    .dots i:nth-child(2) { animation-delay: .2s; } .dots i:nth-child(3) { animation-delay: .4s; }
    @keyframes blink { 0%, 80%, 100% { opacity: .2; } 40% { opacity: 1; } }
    .empty { color: var(--muted); padding: 8px 14px; margin: 0; }
    .blank { flex: 1; display: grid; place-content: center; text-align: center; color: var(--muted); }
    .blank mat-icon { font-size: 44px; width: 44px; height: 44px; margin: 0 auto 8px; color: #a78bfa; opacity: .7; }
    @media (prefers-reduced-motion: reduce) { .st-running, .st-awaiting_approval, .dots i { animation: none; } }
  `],
})
export class StoryView {
  readonly store = inject(RunStore);
  readonly openStage = output<Stage>();
  readonly openNode = output<StoryLine>();
  private feed = viewChild<ElementRef<HTMLDivElement>>('feed');

  readonly story = computed(() => buildStory(this.store.nodeList(), this.store.status()));
  /** What is executing right now, in words (shown while the run is live). */
  readonly nowDoing = computed(() => {
    const s = this.story().stages.find((x) => x.status === 'running' || x.status === 'awaiting_approval');
    return s ? `${s.title}: ${s.line}` : 'Working…';
  });

  constructor() {
    // Keep the newest line in view while the run is live (not when browsing history).
    effect(() => {
      const n = this.story().lines.length;
      const el = this.feed()?.nativeElement;
      if (el && n && this.store.isActive()) setTimeout(() => el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' }));
    });
  }

  statusText(s: string) { return STATUS_TEXT[s] ?? s; }
  openLine(l: StoryLine) { this.openNode.emit(l); }
}
