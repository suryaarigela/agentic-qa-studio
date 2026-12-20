"""RAG service: ingestion (parse -> chunk -> embed -> store) and retrieval for test planning."""
from __future__ import annotations

import asyncio
import hashlib
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from langchain_core.embeddings import Embeddings

from app.config import Settings
from app.llm.factory import create_embeddings, embedding_prefixes
from app.rag.ingest import IngestError, parse_document
from app.rag.store import VectorStore

_SAFE_NAME = re.compile(r"[^A-Za-z0-9 ._()\-]+")


def chunk_ref(hit: dict[str, Any]) -> str:
    """Citable id for a retrieved chunk: its requirement id, else document#chunk."""
    if hit.get("req_ids"):
        return hit["req_ids"][0]
    stem = re.sub(r"[^A-Za-z0-9]+", "-", hit["document"].rsplit(".", 1)[0]).strip("-")[:24] or "doc"
    return f"{stem}#{hit['idx'] + 1}"


def source_label(hit: dict[str, Any]) -> str:
    parts = [hit["document"]]
    if hit.get("page"):
        parts.append(f"p.{hit['page']}")
    if hit.get("section"):
        parts.append(f"§ {hit['section']}")
    return ", ".join(parts)


@dataclass
class Retrieval:
    """Merged result of several queries, trimmed to the planner's context budget."""
    queries: list[dict[str, Any]] = field(default_factory=list)  # [{query, hits:[...]}]
    hits: list[dict[str, Any]] = field(default_factory=list)     # distinct, best score first, within budget
    dropped: int = 0                                             # relevant chunks cut by the budget
    below_threshold: int = 0

    @property
    def refs(self) -> list[str]:
        return [h["ref"] for h in self.hits]


class RagService:
    def __init__(self, settings: Settings, embeddings: Embeddings | None = None):
        self.s = settings
        self.store = VectorStore(settings.rag_db_path)
        self._emb = embeddings
        self.doc_prefix, self.query_prefix = embedding_prefixes(settings)

    @property
    def embeddings(self) -> Embeddings:
        if self._emb is None:
            self._emb = create_embeddings(self.s)
        return self._emb

    def status(self) -> dict[str, Any]:
        return {"embedding_model": self.s.embedding_model, "vector_store": self.store.backend,
                "documents": len(self.store.list_documents()), "top_k": self.s.rag_top_k,
                "max_upload_mb": self.s.rag_max_upload_mb}

    # ---- ingestion -------------------------------------------------------------
    async def ingest(self, filename: str, data: bytes) -> tuple[dict[str, Any], bool]:
        """Returns (document, created). Identical content is not indexed twice."""
        name = _SAFE_NAME.sub("_", filename.rsplit("/", 1)[-1])[:120] or "document"
        if len(data) > self.s.rag_max_upload_mb * 1024 * 1024:
            raise IngestError(f"File is larger than {self.s.rag_max_upload_mb:g} MB")
        if not data:
            raise IngestError("File is empty")
        sha = hashlib.sha256(data).hexdigest()
        if existing := self.store.find_by_hash(sha):
            return existing, False
        if len(self.store.list_documents()) >= self.s.rag_max_documents:
            raise IngestError(f"Document limit reached ({self.s.rag_max_documents}); delete one first")
        parsed = await asyncio.to_thread(parse_document, name, data, chunk_chars=self.s.rag_chunk_chars,
                                         overlap=self.s.rag_chunk_overlap)
        vectors = await self.embeddings.aembed_documents([self.doc_prefix + c.text for c in parsed.chunks])
        doc = {"id": f"doc-{uuid.uuid4().hex[:8]}", "name": name, "kind": parsed.kind, "size": len(data),
               "sha256": sha, "pages": parsed.pages, "embedding_model": self.s.embedding_model,
               "dim": len(vectors[0])}
        chunks = [{"text": c.text, "page": c.page, "section": c.section, "kind": c.kind, "req_ids": c.req_ids,
                   "flags": c.flags, "embedding": v} for c, v in zip(parsed.chunks, vectors)]
        reqs = [{"req_id": r.req_id, "text": r.text, "page": r.page, "section": r.section}
                for r in parsed.requirements]
        await asyncio.to_thread(self.store.add_document, doc, chunks, reqs)
        return self.store.get_document(doc["id"]) or doc, True

    def list_documents(self) -> list[dict[str, Any]]:
        docs = self.store.list_documents()
        for d in docs:
            d["stale"] = d["embedding_model"] != self.s.embedding_model  # needs re-upload after a model change
            d.pop("sha256", None)
        return docs

    def delete(self, doc_id: str) -> bool:
        return self.store.delete_document(doc_id)

    def usable_ids(self, doc_ids: list[str] | None) -> list[str]:
        """Selected (or all) documents indexed with the current embedding model."""
        docs = [d for d in self.store.list_documents() if d["embedding_model"] == self.s.embedding_model]
        known = {d["id"] for d in docs}
        return [i for i in doc_ids if i in known] if doc_ids else sorted(known)

    def requirements(self, doc_ids: list[str]) -> list[dict[str, Any]]:
        return self.store.requirements(doc_ids)

    # ---- retrieval -------------------------------------------------------------
    async def search(self, query: str, doc_ids: list[str], k: int | None = None) -> list[dict[str, Any]]:
        vec = await self.embeddings.aembed_query(self.query_prefix + query)
        hits = await asyncio.to_thread(self.store.search, vec, doc_ids, k or self.s.rag_top_k)
        for h in hits:
            h["ref"], h["source"] = chunk_ref(h), source_label(h)
        return hits

    async def retrieve(self, queries: list[str], doc_ids: list[str]) -> Retrieval:
        """Multi-query retrieval: merge, de-duplicate, apply score floor and context budget."""
        per_query = [(q, await self.search(q, doc_ids)) for q in queries[: self.s.rag_max_queries]]
        return merge_hits(per_query, min_score=self.s.rag_min_score, max_hits=self.s.rag_max_hits,
                          budget_chars=self.s.rag_context_chars)


def merge_hits(per_query: list[tuple[str, list[dict[str, Any]]]], *, min_score: float, max_hits: int,
               budget_chars: int) -> Retrieval:
    """Combine several queries' hits: best score per chunk, score floor, then a context budget."""
    out = Retrieval()
    best: dict[int, dict[str, Any]] = {}
    for q, hits in per_query:
        kept = [h for h in hits if h["score"] >= min_score]
        out.below_threshold += len(hits) - len(kept)
        out.queries.append({"query": q, "hits": hits})
        for h in kept:
            if h["id"] not in best or h["score"] > best[h["id"]]["score"]:
                best[h["id"]] = {**h, "query": q}
    for h in sorted(best.values(), key=lambda x: -x["score"]):
        if len(out.hits) >= max_hits or len(h["text"]) > budget_chars:
            out.dropped += 1
            continue
        budget_chars -= len(h["text"])
        out.hits.append(h)
    return out


def build_queries(instructions: str, brief: dict[str, Any] | None, features: list[str] | None,
                  limit: int) -> list[str]:
    """Context selection: what to look up, derived from the user's goal and the discovered site."""
    qs: list[str] = []
    if instructions.strip():
        qs.append(instructions.strip()[:300])
    for area in (brief or {}).get("focus_areas", []):
        qs.append(str(area)[:200])
    for f in features or []:
        qs.append(str(f)[:200])
    seen, out = set(), []
    for q in qs:
        key = q.lower()
        if key not in seen:
            seen.add(key)
            out.append(q)
    return out[:limit] or ["functional requirements and business rules"]
