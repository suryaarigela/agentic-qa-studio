import { DatePipe, DecimalPipe, JsonPipe } from '@angular/common';
import { Component, computed, inject } from '@angular/core';
import { MatChipsModule } from '@angular/material/chips';
import { MatIconModule } from '@angular/material/icon';
import { RagHits } from '../documents/rag-hits';
import { KIND_LABEL, NodeKind } from '../models';
import { RunStore } from '../run-store';

/** Shows observable execution facts for the selected node (never private model reasoning). */
@Component({
  selector: 'app-node-inspector',
  imports: [DatePipe, DecimalPipe, JsonPipe, MatChipsModule, MatIconModule, RagHits],
  template: `
  @if (node(); as n) {
    <div class="head">
      <span class="kind">{{ kindLabel(n.kind) }}</span>
      <span class="pill tone-{{ n.status }}">{{ n.status.replace('_', ' ') }}</span>
    </div>
    <h3>{{ n.label }}</h3>
    <dl>
      @if (n.agent) { <dt>Agent</dt><dd>{{ n.agent }}</dd> }
      @if (d()['task']) { <dt>Assigned task</dt><dd>{{ d()['task'] }}</dd> }
      <dt>Started</dt><dd>{{ n.started_at | date: 'HH:mm:ss.SSS' }}</dd>
      @if (n.ended_at) { <dt>Ended</dt><dd>{{ n.ended_at | date: 'HH:mm:ss.SSS' }}</dd> }
      @if (n.duration_ms != null) { <dt>Duration</dt><dd>{{ n.duration_ms / 1000 | number: '1.2-2' }} s</dd> }
      @if (d()['model']) { <dt>Model</dt><dd>{{ d()['provider'] }} / {{ d()['model'] }}</dd> }
      @if (d()['tokens']) {
        <dt>Tokens</dt><dd>{{ d()['tokens'].input }} in · {{ d()['tokens'].output }} out</dd>
        <dt>Est. cost</dt><dd>\${{ d()['cost_usd'] | number: '1.4-6' }}</dd>
      }
      @if (d()['knowledge_base']) { <dt>Knowledge base</dt><dd>{{ d()['knowledge_base'].join(', ') }}</dd> }
      @if (d()['requirement_documents']) { <dt>Requirements docs</dt><dd>{{ d()['requirement_documents'].join(', ') }}</dd> }
      @if (d()['embedding_model']) { <dt>Embeddings</dt><dd>{{ d()['embedding_model'] }} @if (d()['vector_store']) { · {{ d()['vector_store'] }} }</dd> }
      @if (d()['query']) { <dt>Query</dt><dd>“{{ d()['query'] }}” (top {{ d()['top_k'] }})</dd> }
      @if (d()['queries']) { <dt>Queries</dt><dd>@for (q of d()['queries']; track $index) { <div>“{{ q }}”</div> }</dd> }
      @if (d()['selected']) {
        <dt>Context selected</dt><dd>{{ d()['selected'].join(', ') || 'none' }}</dd>
        <dt>Context budget</dt><dd>{{ d()['context_chars'] }} / {{ d()['context_budget_chars'] }} chars · {{ d()['dropped_by_budget'] }} dropped by budget · {{ d()['below_min_score'] }} below score {{ d()['min_score'] }}</dd>
      }
      @if (d()['requirements_in_documents'] != null) { <dt>Requirements</dt><dd>{{ d()['requirements_in_documents'] }} in the selected documents</dd> }
      @if (d()['retrieved_requirements']) { <dt>Grounded on</dt><dd>{{ d()['retrieved_requirements'].join(', ') }}</dd> }
      @if (d()['tool']) { <dt>Tool</dt><dd><code>{{ d()['tool'] }}</code></dd> }
      @if (d()['server']) { <dt>MCP server</dt><dd>{{ d()['server'] }} @if (d()['transport']) { ({{ d()['transport'] }}) }</dd> }
      @if (d()['origin']) { <dt>Invoked by</dt><dd>{{ originText(d()['origin']) }}</dd> }
      @if (d()['approval']) { <dt>Approval</dt><dd>{{ d()['approval'] }}</dd> }
      @if (d()['code_access']) { <dt>Code access</dt><dd>{{ d()['code_access'] }}</dd> }
      @if (d()['classification']) { <dt>Classification</dt><dd><b>{{ d()['classification'] }}</b> – {{ d()['reason'] }}</dd> }
      @if (d()['final_confidence']) { <dt>Confidence</dt><dd>LLM said {{ d()['llm_confidence'] }} → {{ d()['final_confidence'] }}</dd> }
      @if (d()['question']) { <dt>Question</dt><dd>{{ d()['question'] }}</dd> }
      @if (d()['action']) { <dt>Gated action</dt><dd>{{ d()['action'] }}</dd> }
      @if (d()['decision']) {
        <dt>Decision</dt><dd>{{ d()['decision'] }} by {{ d()['reviewer'] }}</dd>
        <dt>Approved</dt><dd>{{ d()['approved']?.join(', ') || 'none' }}</dd>
        <dt>Rejected</dt><dd>{{ d()['rejected']?.join(', ') || 'none' }}</dd>
      }
      @if (d()['policy']) { <dt>Policy</dt><dd>{{ d()['policy'] }}</dd> }
      @if (d()['decided_by']) { <dt>Decided by</dt><dd>{{ d()['decided_by'] }}</dd> }
      @if (d()['chosen']) { <dt>Route</dt><dd>{{ d()['candidates']?.join(' | ') }} → <b>{{ d()['chosen'] }}</b></dd> }
      @if (d()['reason']) { <dt>Reason</dt><dd>{{ d()['reason'] }}</dd> }
      @if (d()['verdict']) { <dt>Verdict</dt><dd><b>{{ d()['verdict'] }}</b> – {{ d()['actual_result'] }}</dd> }
      @if (d()['validation']) { <dt>Validation</dt><dd>{{ d()['validation'] | json }}</dd> }
      @if (d()['structured_output']) { <dt>Output schema</dt><dd>{{ d()['structured_output'] }}</dd> }
      @if (d()['elided_messages']) { <dt>Context mgmt</dt><dd>{{ d()['elided_messages'] }} old tool outputs elided ({{ d()['context_chars'] }} chars)</dd> }
    </dl>

    @if (n.error) { <div class="error"><mat-icon>error</mat-icon>{{ n.error }}</div> }
    @if (d()['retries']?.length) { <section><h4>Retries</h4><pre>{{ d()['retries'] | json }}</pre></section> }
    @if (d()['screenshot']) {
      <section><h4>Screenshot</h4><a [href]="d()['screenshot']" target="_blank"><img [src]="d()['screenshot']" alt="screenshot"></a></section>
    }
    @if (d()['patterns']) { <section class="warn"><h4>Guardrail</h4>{{ d()['patterns'] | json }} – {{ d()['action'] }}</section> }
    @if (hits().length) { <section><h4>Retrieved documents ({{ hits().length }})</h4><app-rag-hits [hits]="hits()" /></section> }
    @if (d()['arguments']) { <section><h4>Arguments</h4><pre>{{ d()['arguments'] | json }}</pre></section> }
    @if (d()['tool_calls']?.length) { <section><h4>Tool calls selected</h4><pre>{{ d()['tool_calls'] | json }}</pre></section> }
    @if (d()['prompt']) { <section><h4>Input (prompt preview)</h4><pre>{{ d()['prompt'] | json }}</pre></section> }
    @if (d()['output'] != null) { <section><h4>Output</h4><pre>{{ fmt(d()['output']) }}</pre></section> }
    @if (d()['content']) { <section><h4>Tool result</h4><pre>{{ d()['content'] }}</pre></section> }
    @if (d()['result_preview']) { <section><h4>Result (as sent to LLM)</h4><pre>{{ d()['result_preview'] }}</pre></section> }
    @if (d()['investigation']) { <section><h4>Investigation</h4><pre>{{ d()['investigation'] | json }}</pre></section> }
    @if (d()['drafts']) { <section><h4>Issue drafts</h4><pre>{{ d()['drafts'] | json }}</pre></section> }
    @if (d()['scenario']) { <section><h4>Scenario</h4><pre>{{ d()['scenario'] | json }}</pre></section> }

    <section><h4>Relationships</h4>
      @if (parent(); as p) { <div>Parent: <a (click)="store.selectedId.set(p.id)">{{ p.label }}</a></div> }
      @if (children().length) {
        <div>Children:
          @for (c of children(); track c.id) { <a class="pill child tone-{{ c.status }}" (click)="store.selectedId.set(c.id)">{{ c.label }}</a> }
        </div>
      }
    </section>
    <details><summary>Raw node data</summary><pre>{{ n | json }}</pre></details>
  } @else {
    <p class="empty"><mat-icon>touch_app</mat-icon><br>Click a node in the execution graph<br>to inspect its inputs, outputs, tools and timing.</p>
  }`,
  styles: [`
    :host { display: block; padding: 14px 16px 20px; font-size: 13px; overflow: auto; height: 100%; box-sizing: border-box; color: var(--text); }
    h3 { margin: 6px 0 14px; font-size: 17px; font-weight: 700; color: #fff; letter-spacing: -.01em; }
    h4 { display: flex; align-items: center; gap: 6px; margin: 16px 0 6px; font-size: 10.5px; font-weight: 700;
      text-transform: uppercase; letter-spacing: .1em; color: #a78bfa; }
    .head { display: flex; justify-content: space-between; align-items: center; }
    .kind { font-size: 10.5px; font-weight: 700; text-transform: uppercase; letter-spacing: .12em; color: #67e8f9;
      padding: 3px 9px; border-radius: 6px; background: rgba(34, 211, 238, .1); border: 1px solid rgba(34, 211, 238, .3); }
    dl { display: grid; grid-template-columns: 108px 1fr; gap: 0; margin: 0; border: 1px solid var(--line);
      border-radius: 12px; overflow: hidden; background: var(--card); }
    dt, dd { padding: 7px 10px; border-bottom: 1px solid var(--line); }
    dt { color: var(--muted); font-size: 12px; background: rgba(255,255,255,.02); }
    dd { margin: 0; word-break: break-word; color: #eef1fb; }
    dl > :nth-last-child(-n+2) { border-bottom: 0; }
    code { color: #fbbf24; font-size: 12px; }
    pre { background: #070c1f; border: 1px solid var(--line); border-radius: 10px; padding: 10px; max-height: 260px; overflow: auto;
      white-space: pre-wrap; word-break: break-word; font-size: 11px; margin: 0; color: #c7d2fe; line-height: 1.5; }
    img { max-width: 100%; border: 1px solid var(--line-strong); border-radius: 10px; box-shadow: 0 8px 24px rgba(0,0,0,.4); }
    .error { display: flex; gap: 8px; background: rgba(239, 68, 68, .12); color: #fecaca; padding: 10px;
      border-radius: 10px; margin-top: 12px; border: 1px solid rgba(239, 68, 68, .4); }
    .warn { background: rgba(245, 158, 11, .1); border: 1px solid rgba(245, 158, 11, .4); color: #fde68a;
      padding: 4px 12px 10px; border-radius: 10px; margin-top: 12px; }
    .warn h4 { color: #fbbf24; }
    a { color: #a5b4fc; cursor: pointer; }
    .child { margin: 3px 6px 3px 0; cursor: pointer; text-decoration: none; }
    .empty { color: var(--muted); text-align: center; margin-top: 40px; line-height: 1.6; }
    details { margin-top: 14px; } summary { cursor: pointer; color: var(--muted); font-size: 12px; margin-bottom: 6px; }
  `],
})
export class NodeInspector {
  readonly store = inject(RunStore);
  readonly node = this.store.selected;
  readonly d = computed(() => this.node()?.data ?? {});
  readonly parent = computed(() => {
    const n = this.node();
    return n?.parent_id ? this.store.nodes()[n.parent_id] ?? null : null;
  });
  readonly children = computed(() => {
    const id = this.node()?.id;
    return id ? this.store.nodeList().filter((c) => c.parent_id === id) : [];
  });
  /** Retrieved RAG passages (objects with a citable ref), not plain document-name lists. */
  readonly hits = computed(() => {
    const docs = this.d()['documents'];
    return Array.isArray(docs) ? docs.filter((x: any) => x && typeof x === 'object' && 'ref' in x) : [];
  });
  kindLabel(k: NodeKind) { return KIND_LABEL[k] ?? k; }
  originText(o: string) {
    return ({ harness: 'harness (deterministic evidence capture)', agent: 'agent code (deterministic step)',
      llm: 'LLM tool selection' } as Record<string, string>)[o] ?? o;
  }
  fmt(v: unknown) { return typeof v === 'string' ? v : JSON.stringify(v, null, 2); }
}
