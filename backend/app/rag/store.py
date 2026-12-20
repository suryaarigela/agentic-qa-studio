"""Lightweight vector store: SQLite + the sqlite-vec extension (exact cosine search).

Embeddings are stored as float32 BLOBs (the sqlite-vec vector format) next to chunk text,
page/section metadata and requirement ids, so one file holds the whole knowledge base.
If the Python build cannot load SQLite extensions, the same BLOBs are scored with numpy.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np

log = logging.getLogger("rag.store")

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  kind TEXT NOT NULL,
  size INTEGER NOT NULL,
  sha256 TEXT NOT NULL UNIQUE,
  pages INTEGER NOT NULL,
  embedding_model TEXT NOT NULL,
  dim INTEGER NOT NULL,
  chunk_count INTEGER NOT NULL,
  requirement_count INTEGER NOT NULL,
  flagged_chunks INTEGER NOT NULL,
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS chunks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  doc_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  idx INTEGER NOT NULL,
  text TEXT NOT NULL,
  page INTEGER,
  section TEXT NOT NULL,
  kind TEXT NOT NULL,
  req_ids TEXT NOT NULL,
  flags TEXT NOT NULL,
  embedding BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS chunks_doc ON chunks(doc_id);
CREATE TABLE IF NOT EXISTS requirements (
  doc_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  req_id TEXT NOT NULL,
  text TEXT NOT NULL,
  page INTEGER,
  section TEXT NOT NULL,
  PRIMARY KEY (doc_id, req_id)
);
"""


def to_blob(vec: list[float]) -> bytes:
    return np.asarray(vec, dtype=np.float32).tobytes()


class VectorStore:
    def __init__(self, path: Path | str):
        self._lock = threading.Lock()
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self.backend = "numpy"
        try:
            import sqlite_vec
            self.db.enable_load_extension(True)
            sqlite_vec.load(self.db)
            self.db.enable_load_extension(False)
            self.backend = f"sqlite-vec {self.db.execute('select vec_version()').fetchone()[0]}"
        except (AttributeError, ImportError, sqlite3.Error) as exc:
            log.warning("sqlite-vec unavailable (%s): using numpy cosine search", exc)

    def close(self) -> None:
        self.db.close()

    # ---- documents -------------------------------------------------------------
    def find_by_hash(self, sha256: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM documents WHERE sha256=?", (sha256,)).fetchone()
        return dict(row) if row else None

    def add_document(self, doc: dict[str, Any], chunks: list[dict[str, Any]],
                     requirements: list[dict[str, Any]]) -> None:
        with self._lock, self.db:
            self.db.execute(
                "INSERT INTO documents (id,name,kind,size,sha256,pages,embedding_model,dim,chunk_count,"
                "requirement_count,flagged_chunks,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (doc["id"], doc["name"], doc["kind"], doc["size"], doc["sha256"], doc["pages"],
                 doc["embedding_model"], doc["dim"], len(chunks), len(requirements),
                 sum(1 for c in chunks if c["flags"]), time.time()))
            self.db.executemany(
                "INSERT INTO chunks (doc_id,idx,text,page,section,kind,req_ids,flags,embedding) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                [(doc["id"], i, c["text"], c["page"], c["section"], c["kind"], json.dumps(c["req_ids"]),
                  json.dumps(c["flags"]), to_blob(c["embedding"])) for i, c in enumerate(chunks)])
            self.db.executemany(
                "INSERT OR IGNORE INTO requirements (doc_id,req_id,text,page,section) VALUES (?,?,?,?,?)",
                [(doc["id"], r["req_id"], r["text"], r["page"], r["section"]) for r in requirements])

    def list_documents(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.execute("SELECT * FROM documents ORDER BY created_at DESC")]

    def get_document(self, doc_id: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
        return dict(row) if row else None

    def delete_document(self, doc_id: str) -> bool:
        with self._lock, self.db:
            return self.db.execute("DELETE FROM documents WHERE id=?", (doc_id,)).rowcount > 0

    def requirements(self, doc_ids: list[str]) -> list[dict[str, Any]]:
        if not doc_ids:
            return []
        q = ",".join("?" * len(doc_ids))
        rows = self.db.execute(
            f"SELECT r.*, d.name AS document FROM requirements r JOIN documents d ON d.id=r.doc_id "
            f"WHERE r.doc_id IN ({q}) ORDER BY d.created_at, r.rowid", doc_ids)
        return [dict(r) for r in rows]

    # ---- search ----------------------------------------------------------------
    def search(self, query_vec: list[float], doc_ids: list[str], k: int) -> list[dict[str, Any]]:
        """Exact top-k cosine search restricted to the given documents."""
        if not doc_ids:
            return []
        q = ",".join("?" * len(doc_ids))
        cols = ("c.id, c.doc_id, c.idx, c.text, c.page, c.section, c.kind, c.req_ids, c.flags, "
                "d.name AS document")
        if self.backend.startswith("sqlite-vec"):
            rows = self.db.execute(
                f"SELECT {cols}, vec_distance_cosine(c.embedding, ?) AS distance FROM chunks c "
                f"JOIN documents d ON d.id=c.doc_id WHERE c.doc_id IN ({q}) ORDER BY distance LIMIT ?",
                [to_blob(query_vec), *doc_ids, k]).fetchall()
            hits = [dict(r) for r in rows]
        else:
            rows = self.db.execute(f"SELECT {cols}, c.embedding FROM chunks c JOIN documents d "
                                   f"ON d.id=c.doc_id WHERE c.doc_id IN ({q})", doc_ids).fetchall()
            if not rows:
                return []
            m = np.stack([np.frombuffer(r["embedding"], dtype=np.float32) for r in rows])
            v = np.asarray(query_vec, dtype=np.float32)
            sims = m @ v / (np.linalg.norm(m, axis=1) * np.linalg.norm(v) + 1e-12)
            order = np.argsort(-sims)[:k]
            hits = []
            for i in order:
                d = {k2: rows[i][k2] for k2 in rows[i].keys() if k2 != "embedding"}
                d["distance"] = float(1 - sims[i])
                hits.append(d)
        for h in hits:
            h["score"] = round(1 - float(h.pop("distance")), 4)
            h["req_ids"] = json.loads(h["req_ids"])
            h["flags"] = json.loads(h["flags"])
        return hits
