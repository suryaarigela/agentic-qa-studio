"""Retrieval evaluation for the RAG pipeline (real embedding model, demo requirements document).

    cd backend && uv run python -m evals.rag_retrieval [--k 4]

Indexes demo-cinema/requirements/reelseat-requirements.md into a temporary vector store and checks,
for each golden question, whether the requirement that answers it is retrieved.
Metrics: hit@1 (top result is right), recall@k (right one is in the top k), MRR (mean reciprocal rank).
"""
from __future__ import annotations

import argparse
import asyncio
import tempfile
from pathlib import Path

from app.config import Settings
from app.rag.service import RagService

DOC = Path(__file__).resolve().parents[2] / "demo-cinema" / "requirements" / "reelseat-requirements.md"

# question a tester (or the planner's query builder) would ask -> requirement that answers it
GOLDEN: list[tuple[str, str]] = [
    ("how much does a child ticket cost", "REQ-PRC-02"),
    ("verify the order total for 2 adults and 1 child", "REQ-PRC-04"),
    ("booking fee per ticket", "REQ-PRC-03"),
    ("price of an adult ticket", "REQ-PRC-01"),
    ("checkout with an empty or invalid email address", "REQ-CHK-03"),
    ("purchase without entering a name", "REQ-CHK-02"),
    ("what is shown after a successful purchase", "REQ-CHK-04"),
    ("sold out showtime cannot be selected", "REQ-SHOW-02"),
    ("continue to checkout without picking a showtime", "REQ-SHOW-04"),
    ("maximum number of tickets per order", "REQ-LIM-02"),
    ("order with zero tickets", "REQ-LIM-01"),
    ("header navigation links return 404", "REQ-NAV-01"),
    ("back to movies link", "REQ-NAV-02"),
    ("summary updates when quantities change", "REQ-PRC-05"),
]


async def main(k: int) -> int:
    with tempfile.TemporaryDirectory() as tmp:
        rag = RagService(Settings(data_dir=Path(tmp)))
        doc, _ = await rag.ingest(DOC.name, DOC.read_bytes())
        hits1 = found = 0
        rr = 0.0
        print(f"model={rag.s.embedding_model} store={rag.store.backend} chunks={doc['chunk_count']} k={k}\n")
        for q, want in GOLDEN:
            refs = [h["ref"] for h in await rag.search(q, [doc["id"]], k)]
            rank = refs.index(want) + 1 if want in refs else None
            hits1 += rank == 1
            found += rank is not None
            rr += 1 / rank if rank else 0
            mark = "ok " if rank == 1 else ("~  " if rank else "MISS")
            print(f"{mark} {want:<11} rank={rank or '-':<2} {q!r:<58} top={refs[:3]}")
        n = len(GOLDEN)
        print(f"\nhit@1={hits1 / n:.2f}  recall@{k}={found / n:.2f}  MRR={rr / n:.2f}  (n={n})")
        return 0 if found / n >= 0.9 else 1  # usable as a CI gate


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--k", type=int, default=4)
    raise SystemExit(asyncio.run(main(ap.parse_args().k)))
