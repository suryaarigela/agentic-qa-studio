import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { AppConfig, ExecutionEvent, McpServerStatus, RagHit, RequirementDoc, RunDetail, RunSummary } from './models';

@Injectable({ providedIn: 'root' })
export class ApiService {
  private http = inject(HttpClient);

  config() { return this.http.get<AppConfig>('/api/config'); }
  mcpServers() { return this.http.get<McpServerStatus[]>('/api/mcp/servers'); }
  runs() { return this.http.get<RunSummary[]>('/api/runs'); }
  run(id: string) { return this.http.get<RunDetail>(`/api/runs/${id}`); }
  events(id: string) { return this.http.get<ExecutionEvent[]>(`/api/runs/${id}/events`); }
  startRun(body: { url: string; instructions: string; mode: string; document_ids?: string[] }) {
    return this.http.post<{ run_id: string }>('/api/runs', body);
  }

  // Requirements knowledge base (RAG)
  documents() { return this.http.get<RequirementDoc[]>('/api/documents'); }
  uploadDocument(file: File) {
    const form = new FormData();
    form.append('file', file, file.name);
    return this.http.post<RequirementDoc & { created: boolean }>('/api/documents', form);
  }
  deleteDocument(id: string) { return this.http.delete(`/api/documents/${id}`); }
  searchDocuments(query: string, document_ids: string[], k = 4) {
    return this.http.post<RagHit[]>('/api/documents/search', { query, document_ids, k });
  }
  /** Human-in-the-loop decision for a run paused at the approval interrupt. */
  decide(id: string, approved: string[], comment = '') {
    return this.http.post(`/api/runs/${id}/approval`, { approved, comment, reviewer: 'dashboard user' });
  }
  control(id: string, action: 'pause' | 'resume' | 'cancel') {
    return this.http.post(`/api/runs/${id}/${action}`, {});
  }

  /** Server-Sent Events stream of real backend execution events (replay + live). */
  stream(id: string): Observable<ExecutionEvent> {
    return new Observable<ExecutionEvent>((sub) => {
      const es = new EventSource(`/api/runs/${id}/stream`);
      es.addEventListener('execution', (m) => sub.next(JSON.parse((m as MessageEvent).data)));
      es.addEventListener('end', () => { es.close(); sub.complete(); });
      es.onerror = () => {
        // EventSource auto-reconnects (sending Last-Event-ID); only stop if closed for good.
        if (es.readyState === EventSource.CLOSED) sub.complete();
      };
      return () => es.close();
    });
  }
}
