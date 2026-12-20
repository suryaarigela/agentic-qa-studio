import {
  AfterViewInit, Component, ElementRef, OnDestroy, effect, inject, input, output, viewChild,
} from '@angular/core';
import cytoscape, { Core, ElementDefinition } from 'cytoscape';
import dagre from 'cytoscape-dagre';
import { ExecEdge, ExecNode, KIND_LABEL } from '../models';
import { RunStore } from '../run-store';

cytoscape.use(dagre);

/** Kinds hidden in compact mode; their children re-attach to the nearest visible ancestor. */
const COMPACT_HIDDEN = new Set(['mcp_client', 'mcp_server', 'tool_response']);

const STATUS_COLOR: Record<string, string> = {
  pending: '#7c86a8', running: '#3b82f6', completed: '#22c55e', failed: '#ef4444',
  awaiting_approval: '#f59e0b', skipped: '#475569',
};
/** Dark node fills tinted by status (the border carries the full status colour). */
const STATUS_FILL: Record<string, string> = {
  pending: '#121a36', running: '#102552', completed: '#0e2a26', failed: '#3a1320',
  awaiting_approval: '#3a2a0c', skipped: '#10162c',
};
/** Accent fill for the "spine" nodes (request / supervisor / agents) so the hierarchy reads at a glance. */
const AGENT_FILL: Record<string, string> = {
  supervisor: '#2a1d5c', discovery: '#0c3346', planner: '#3a2c0b', executor: '#132f5e',
  investigator: '#3f1636', reporter: '#0c3a2c',
};
const KIND_SHAPE: Record<string, string> = {
  request: 'round-hexagon', supervisor: 'round-octagon', agent: 'round-rectangle', task: 'round-tag',
  llm: 'ellipse', tool_selection: 'round-diamond', mcp_client: 'round-rectangle', mcp_server: 'barrel',
  mcp_tool: 'round-rectangle', tool_response: 'round-rectangle', agent_output: 'round-pentagon',
  routing: 'diamond', guardrail: 'round-triangle', rag: 'barrel', approval: 'star', report: 'round-rectangle',
};
const KIND_SIZE: Record<string, [number, number]> = {
  request: [150, 48], supervisor: [160, 52], agent: [170, 50], task: [170, 40],
  routing: [130, 40], llm: [110, 34], agent_output: [140, 38],
};

@Component({
  selector: 'app-execution-graph',
  template: `<div #host class="host"></div>
    <div class="legend">
      @for (s of legend; track s[0]) { <span><i [style.background]="s[1]" [style.box-shadow]="'0 0 8px ' + s[1]"></i>{{ s[0] }}</span> }
    </div>`,
  styles: [`
    :host { display: block; position: relative; height: 100%; }
    .host { position: absolute; inset: 0; }
    .legend { position: absolute; left: 12px; bottom: 10px; display: flex; gap: 14px; font-size: 11px;
      background: rgba(12, 19, 48, .82); backdrop-filter: blur(8px); padding: 7px 12px; border-radius: 10px;
      color: #b9c2e3; border: 1px solid rgba(129, 140, 248, .2); box-shadow: 0 6px 20px rgba(0,0,0,.35); }
    .legend i { display: inline-block; width: 9px; height: 9px; border-radius: 50%; margin-right: 6px; vertical-align: -1px; }
  `],
})
export class ExecutionGraph implements AfterViewInit, OnDestroy {
  readonly nodes = input.required<ExecNode[]>();
  readonly edges = input.required<ExecEdge[]>();
  readonly selectedId = input<string | null>(null);
  readonly compact = input(false);
  readonly nodeSelected = output<string>();

  private store = inject(RunStore);
  private host = viewChild.required<ElementRef<HTMLDivElement>>('host');
  private cy?: Core;
  private layoutTimer?: ReturnType<typeof setTimeout>;
  private animTimer?: ReturnType<typeof setInterval>;
  private lastCount = -1;
  private userMoved = false;
  readonly legend = Object.entries({
    Pending: STATUS_COLOR['pending'], Executing: STATUS_COLOR['running'], Completed: STATUS_COLOR['completed'],
    Failed: STATUS_COLOR['failed'], 'Awaiting approval': STATUS_COLOR['awaiting_approval'], Skipped: STATUS_COLOR['skipped'],
  });

  constructor() {
    effect(() => this.sync(this.nodes(), this.edges(), this.compact()));
    effect(() => {
      const id = this.selectedId();
      if (!this.cy) return;
      this.cy.$('node:selected').unselect();
      if (id) this.cy.$id(id).select();
    });
    // Animate the edge into a node whenever a real backend event touches it.
    effect(() => {
      const p = this.store.pulse();
      if (!p || !this.cy) return;
      const target = this.cy.$id(p.id);
      target.connectedEdges().filter((e) => e.target().id() === p.id).forEach((e) => {
        e.addClass('flash');
        setTimeout(() => e.removeClass('flash'), 900);
      });
    });
  }

  ngAfterViewInit() {
    this.cy = cytoscape({
      container: this.host().nativeElement,
      minZoom: 0.1, maxZoom: 2.5, wheelSensitivity: 0.3,
      style: [
        { selector: 'node', style: {
          'shape': 'data(shape)' as any, 'width': 'data(w)', 'height': 'data(h)',
          'background-color': 'data(fill)', 'border-width': 2, 'border-color': 'data(color)',
          'label': 'data(display)', 'text-wrap': 'wrap', 'text-max-width': 'data(tw)', 'font-size': 10,
          'text-valign': 'center', 'text-halign': 'center', 'color': '#dfe5f7', 'font-family': 'Inter, system-ui, sans-serif',
          'font-weight': 500, 'line-height': 1.25,
        } },
        { selector: 'node[kind="request"], node[kind="supervisor"], node[kind="agent"]', style: {
          'font-weight': 700, 'font-size': 11.5, 'border-width': 2.5, 'color': '#ffffff',
          'underlay-color': 'data(color)', 'underlay-opacity': 0.12, 'underlay-padding': 5 } as any },
        { selector: 'node[kind="request"]', style: {
          'background-fill': 'linear-gradient', 'background-gradient-stop-colors': '#4f46e5 #7c3aed #0891b2',
          'background-gradient-direction': 'to-right' } as any },
        { selector: 'node.running', style: {
          'border-width': 3, 'underlay-color': '#3b82f6', 'underlay-opacity': 0.35, 'underlay-padding': 9,
          'color': '#ffffff' } as any },
        { selector: 'node.failed', style: { 'underlay-color': '#ef4444', 'underlay-opacity': 0.22, 'underlay-padding': 6 } as any },
        { selector: 'node.awaiting_approval', style: { 'underlay-color': '#f59e0b', 'underlay-opacity': 0.3, 'underlay-padding': 7 } as any },
        { selector: 'node.skipped', style: { 'opacity': 0.5, 'border-style': 'dashed', 'color': '#8d98bd' } },
        { selector: 'node:selected', style: {
          'border-color': '#e9d5ff', 'border-width': 3, 'overlay-color': '#a78bfa', 'overlay-opacity': 0.18, 'overlay-padding': 8 } },
        { selector: 'edge', style: {
          'width': 1.4, 'line-color': '#2e3a66', 'target-arrow-color': '#3b4a80', 'target-arrow-shape': 'triangle',
          'curve-style': 'bezier', 'arrow-scale': 0.8 } },
        { selector: 'edge.active', style: {
          'line-color': '#60a5fa', 'target-arrow-color': '#60a5fa', 'width': 2.6, 'line-style': 'dashed',
          'line-dash-pattern': [8, 4], 'underlay-color': '#3b82f6', 'underlay-opacity': 0.25, 'underlay-padding': 3 } as any },
        { selector: 'edge.flash', style: { 'line-color': '#a5f3fc', 'target-arrow-color': '#a5f3fc', 'width': 4,
          'underlay-color': '#22d3ee', 'underlay-opacity': 0.4, 'underlay-padding': 4 } as any },
        { selector: 'edge[kind="handoff"]', style: {
          'line-color': '#c084fc', 'target-arrow-color': '#c084fc', 'line-style': 'dashed', 'curve-style': 'unbundled-bezier',
          'width': 1.6, 'label': 'data(label)', 'font-size': 9, 'color': '#e9d5ff', 'text-background-color': '#1b1240',
          'text-background-opacity': 1, 'text-background-padding': '3px', 'text-background-shape': 'roundrectangle',
          'text-border-color': '#7c3aed', 'text-border-width': 1, 'text-border-opacity': 0.6 } as any },
        { selector: 'edge[kind="delegation"]', style: { 'line-color': '#8b5cf6', 'target-arrow-color': '#8b5cf6', 'width': 2.2 } },
      ],
    });
    this.cy.on('tap', 'node', (e) => this.nodeSelected.emit(e.target.id()));
    this.cy.on('dragfree pan zoom', (e) => { if (e.originalEvent) this.userMoved = true; });
    // Marching-ants animation on edges into executing nodes.
    // Plus a breathing glow on executing nodes.
    let offset = 0, tick = 0;
    this.animTimer = setInterval(() => {
      offset = (offset + 2) % 24;
      tick++;
      this.cy?.edges('.active').style('line-dash-offset', -offset);
      this.cy?.nodes('.running').style('underlay-opacity' as any, 0.2 + 0.25 * (1 + Math.sin(tick / 4)) / 2);
    }, 60);
    this.sync(this.nodes(), this.edges(), this.compact());
  }

  ngOnDestroy() {
    clearInterval(this.animTimer);
    clearTimeout(this.layoutTimer);
    this.cy?.destroy();
  }

  fit() { this.cy?.fit(undefined, 30); this.userMoved = true; }
  followLive() { this.userMoved = false; this.follow(); }

  private display(n: ExecNode): string {
    const label = n.label.length > 34 ? n.label.slice(0, 33) + '…' : n.label;
    const kind = KIND_LABEL[n.kind] ?? n.kind;
    return label.toLowerCase().startsWith(kind.toLowerCase()) ? label : `${kind}\n${label}`;
  }

  private visibleParent(n: ExecNode, byId: Map<string, ExecNode>, compact: boolean): string | null {
    let p = n.parent_id ? byId.get(n.parent_id) : undefined;
    while (p && compact && COMPACT_HIDDEN.has(p.kind)) p = p.parent_id ? byId.get(p.parent_id) : undefined;
    return p ? p.id : null;
  }

  private sync(nodes: ExecNode[], edges: ExecEdge[], compact: boolean) {
    const cy = this.cy;
    if (!cy) return;
    const byId = new Map(nodes.map((n) => [n.id, n]));
    const visible = nodes.filter((n) => !(compact && COMPACT_HIDDEN.has(n.kind)));
    const els: ElementDefinition[] = [];
    for (const n of visible) {
      const [w, h] = KIND_SIZE[n.kind] ?? [120, 34];
      const color = STATUS_COLOR[n.status] ?? STATUS_COLOR['pending'];
      const spine = n.kind === 'supervisor' || n.kind === 'agent';
      const fill = spine && n.status !== 'failed' && n.status !== 'skipped'
        ? AGENT_FILL[n.agent ?? ''] ?? AGENT_FILL['supervisor'] : STATUS_FILL[n.status] ?? STATUS_FILL['pending'];
      els.push({ group: 'nodes', data: {
        id: n.id, kind: n.kind, shape: KIND_SHAPE[n.kind] ?? 'round-rectangle', w, h, tw: w - 12, color, fill,
        display: this.display(n),
      }, classes: n.status });
      const parent = this.visibleParent(n, byId, compact);
      if (parent) {
        els.push({ group: 'edges', data: { id: `h-${parent}-${n.id}`, source: parent, target: n.id, kind: 'tree' },
          classes: n.status === 'running' ? 'active' : '' });
      }
    }
    const vis = new Set(visible.map((n) => n.id));
    edges.forEach((e, i) => {
      if (vis.has(e.source) && vis.has(e.target)) {
        els.push({ group: 'edges', data: { id: `x-${i}-${e.source}-${e.target}`, source: e.source, target: e.target,
          kind: e.kind, label: e.label } });
      }
    });

    cy.batch(() => {
      const ids = new Set(els.map((e) => e.data.id!));
      cy.elements().filter((e) => !ids.has(e.id())).remove();
      for (const el of els) {
        const existing = cy.getElementById(el.data.id!);
        if (existing.nonempty()) {
          existing.data(el.data);
          existing.classes(el.classes as string ?? '');
          // Drop the animated glow bypass once a node stops executing.
          if (el.group === 'nodes' && el.classes !== 'running') existing.removeStyle('underlay-opacity');
        } else {
          cy.add(el);
        }
      }
    });
    if (cy.nodes().length !== this.lastCount) {
      this.lastCount = cy.nodes().length;
      clearTimeout(this.layoutTimer);
      this.layoutTimer = setTimeout(() => this.layout(), 250);
    }
  }

  private layout() {
    const cy = this.cy;
    if (!cy) return;
    // Only the hierarchy shapes the layout; hand-off/delegation edges are drawn as overlays.
    const layout = cy.elements().not('edge[kind="handoff"], edge[kind="delegation"]').layout({
      name: 'dagre', rankDir: 'TB', nodeSep: 18, rankSep: 46, edgeSep: 8, animate: false, fit: false, padding: 30,
    } as any);
    layout.one('layoutstop', () => this.follow());
    layout.run();
  }

  /** Auto-follow: keep the most recently started executing node in view at a readable zoom. */
  private follow() {
    const cy = this.cy;
    if (!cy || this.userMoved) return;
    cy.fit(undefined, 30);
    if (cy.zoom() >= 0.75) return; // whole graph is readable
    // A pending human approval is where attention is needed; otherwise the newest executing node.
    const waiting = this.nodes().find((n) => n.status === 'awaiting_approval' && cy.$id(n.id).nonempty());
    const running = this.nodes().filter((n) => n.status === 'running' && cy.$id(n.id).nonempty());
    const focus = waiting ?? running.sort((a, b) => b.started_at - a.started_at)[0];
    cy.zoom(0.85);
    if (focus) {
      cy.center(cy.$id(focus.id).closedNeighborhood());
    } else {
      // Finished run: start at the top of the hierarchy (user request) so it reads top-down.
      const root = cy.nodes('[kind="request"]').first();
      if (root.nonempty()) cy.pan({ x: cy.width() / 2 - root.position('x') * 0.85, y: 50 - root.position('y') * 0.85 });
    }
  }
}
