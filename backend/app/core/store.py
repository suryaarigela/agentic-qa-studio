"""SQLite persistence for runs and execution events (enables history + replay)."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import aiosqlite

UNFINISHED = ("running", "paused", "queued", "cancelling", "awaiting_approval")

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL,
  status TEXT NOT NULL,
  url TEXT NOT NULL,
  mode TEXT NOT NULL,
  instructions TEXT NOT NULL,
  summary TEXT,
  result_json TEXT
);
CREATE TABLE IF NOT EXISTS events (
  run_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  ts REAL NOT NULL,
  body TEXT NOT NULL,
  PRIMARY KEY (run_id, seq)
);
"""


class Store:
    def __init__(self, path: Path):
        self.path = path
        self._db: aiosqlite.Connection | None = None

    async def open(self) -> None:
        self._db = await aiosqlite.connect(self.path)
        self._db.row_factory = aiosqlite.Row
        await self._db.execute("PRAGMA journal_mode=WAL")
        await self._db.executescript(SCHEMA)
        try:  # migration: how often a run was resumed after a restart (bounds crash loops)
            await self._db.execute("ALTER TABLE runs ADD COLUMN resumes INTEGER NOT NULL DEFAULT 0")
        except aiosqlite.OperationalError:
            pass
        await self._db.commit()

    async def unfinished_runs(self) -> list[dict[str, Any]]:
        """Runs a previous backend process left unfinished (candidates for resume after a restart)."""
        cur = await self.db.execute(
            "SELECT id, url, mode, instructions, status, resumes FROM runs "
            f"WHERE status IN ({','.join('?' * len(UNFINISHED))})", tuple(UNFINISHED))
        return [dict(r) for r in await cur.fetchall()]

    async def mark_resumed(self, run_id: str) -> None:
        await self.db.execute("UPDATE runs SET resumes = resumes + 1 WHERE id=?", (run_id,))
        await self.db.commit()

    async def max_seq(self, run_id: str) -> int:
        cur = await self.db.execute("SELECT COALESCE(MAX(seq), 0) FROM events WHERE run_id=?", (run_id,))
        return (await cur.fetchone())[0]

    async def close(self) -> None:
        if self._db:
            await self._db.close()

    @property
    def db(self) -> aiosqlite.Connection:
        assert self._db is not None, "store not opened"
        return self._db

    async def create_run(self, run_id: str, url: str, mode: str, instructions: str) -> None:
        now = time.time()
        await self.db.execute(
            "INSERT INTO runs (id, created_at, updated_at, status, url, mode, instructions) VALUES (?,?,?,?,?,?,?)",
            (run_id, now, now, "queued", url, mode, instructions),
        )
        await self.db.commit()

    async def update_run(self, run_id: str, *, status: str | None = None, summary: str | None = None,
                         result: dict[str, Any] | None = None) -> None:
        sets, args = ["updated_at=?"], [time.time()]
        if status is not None:
            sets.append("status=?"); args.append(status)
        if summary is not None:
            sets.append("summary=?"); args.append(summary)
        if result is not None:
            sets.append("result_json=?"); args.append(json.dumps(result, default=str))
        args.append(run_id)
        await self.db.execute(f"UPDATE runs SET {', '.join(sets)} WHERE id=?", args)
        await self.db.commit()

    async def list_runs(self, limit: int = 50) -> list[dict[str, Any]]:
        cur = await self.db.execute(
            "SELECT id, created_at, updated_at, status, url, mode, instructions, summary FROM runs ORDER BY created_at DESC LIMIT ?",
            (limit,),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def get_run(self, run_id: str) -> dict[str, Any] | None:
        cur = await self.db.execute("SELECT * FROM runs WHERE id=?", (run_id,))
        row = await cur.fetchone()
        if not row:
            return None
        d = dict(row)
        d["result"] = json.loads(d.pop("result_json") or "null")
        return d

    async def add_event(self, run_id: str, seq: int, ts: float, body: dict[str, Any]) -> None:
        await self.db.execute(
            "INSERT INTO events (run_id, seq, ts, body) VALUES (?,?,?,?)",
            (run_id, seq, ts, json.dumps(body, default=str)),
        )
        await self.db.commit()

    async def get_events(self, run_id: str, after: int = 0) -> list[dict[str, Any]]:
        cur = await self.db.execute(
            "SELECT body FROM events WHERE run_id=? AND seq>? ORDER BY seq", (run_id, after)
        )
        return [json.loads(r["body"]) for r in await cur.fetchall()]
