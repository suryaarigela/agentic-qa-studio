"""Document ingestion: parse PDF/text, split into requirement-aware chunks.

Chunking strategy (context engineering):
- Lines that start with a requirement id (REQ-12, FR-3, REQ-PRC-01 ...) become one chunk each,
  prefixed with their section heading, so retrieval returns whole, citable requirements.
- Other prose is split with LangChain's RecursiveCharacterTextSplitter (size + overlap).
- Every chunk keeps its source page and section for references and traceability.
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field

from langchain_text_splitters import RecursiveCharacterTextSplitter

from app.core.security import detect_injection

MAX_PDF_PAGES = 200
SUPPORTED = {".pdf": "pdf", ".txt": "text", ".md": "markdown", ".markdown": "markdown"}

# Requirement ids: REQ-12, FR-3, NFR-2.1, US-101, REQ-PRC-01, BR_7 ...
REQ_ID = r"[A-Z]{2,5}(?:[-_][A-Z0-9]{1,8})*[-_]\d{1,4}(?:\.\d{1,3})?"
_REQ_LINE = re.compile(rf"^\s*(?:[-*•]\s*)?\[?(?P<id>{REQ_ID})\]?\s*[:.)\-–—]\s*(?P<text>\S.*)$")
_REQ_ANY = re.compile(rf"\b{REQ_ID}\b")
_MD_HEADING = re.compile(r"^\s*#{1,6}\s+(?P<h>.+?)\s*#*\s*$")
_NUM_HEADING = re.compile(r"^\s*(?:Section\s+)?\d+(?:\.\d+)*\.?\s+(?P<h>[A-Z][^.:;]{2,70})$")


class IngestError(ValueError):
    pass


@dataclass
class Requirement:
    req_id: str
    text: str
    page: int | None
    section: str


@dataclass
class Chunk:
    text: str
    page: int | None
    section: str
    kind: str                                   # "requirement" | "text"
    req_ids: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)  # prompt-injection patterns found (untrusted data)


@dataclass
class ParsedDocument:
    kind: str
    pages: int
    chunks: list[Chunk]
    requirements: list[Requirement]


def parse_pages(filename: str, data: bytes) -> tuple[str, list[tuple[int | None, str]]]:
    """Return (kind, [(page_number, text)]). Text files are a single page-less unit."""
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    kind = SUPPORTED.get(ext)
    if not kind:
        raise IngestError(f"Unsupported file type '{ext or filename}'. Upload PDF, TXT or MD.")
    if kind == "pdf":
        if not data.startswith(b"%PDF-"):
            raise IngestError("File has a .pdf name but is not a PDF document")
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError
        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise IngestError("Encrypted PDFs are not supported")
            if len(reader.pages) > MAX_PDF_PAGES:
                raise IngestError(f"PDF has {len(reader.pages)} pages (max {MAX_PDF_PAGES})")
            pages = [(i, p.extract_text() or "") for i, p in enumerate(reader.pages, 1)]
        except PdfReadError as exc:
            raise IngestError(f"Could not read PDF: {exc}") from exc
        if not any(t.strip() for _, t in pages):
            raise IngestError("No extractable text in this PDF (scanned images are not supported)")
        return kind, pages
    if b"\x00" in data[:4096]:
        raise IngestError("File looks binary, not text")
    return kind, [(None, data.decode("utf-8", errors="replace"))]


def _heading(line: str) -> str | None:
    if m := _MD_HEADING.match(line):
        return m.group("h").strip()
    if (m := _NUM_HEADING.match(line)) and not _REQ_LINE.match(line):
        return line.strip()
    return None


def split_document(pages: list[tuple[int | None, str]], *, chunk_chars: int = 700,
                   overlap: int = 100) -> tuple[list[Chunk], list[Requirement]]:
    splitter = RecursiveCharacterTextSplitter(chunk_size=chunk_chars, chunk_overlap=overlap,
                                              separators=["\n\n", "\n", ". ", " ", ""])
    chunks: list[Chunk] = []
    reqs: dict[str, Requirement] = {}
    section = ""
    prose: list[str] = []
    prose_page: int | None = None
    current: Requirement | None = None

    def flush_prose() -> None:
        nonlocal prose, prose_page
        text = "\n".join(prose).strip()
        if text:
            for piece in splitter.split_text(text):
                body = f"{section}\n{piece}" if section else piece
                chunks.append(Chunk(body, prose_page, section, "text", sorted(set(_REQ_ANY.findall(piece)))))
        prose, prose_page = [], None

    def flush_req() -> None:
        nonlocal current
        if current:
            body = f"{current.req_id}: {current.text}"
            pieces = splitter.split_text(body) if len(body) > chunk_chars else [body]
            for piece in pieces:
                text = f"{current.section}\n{piece}" if current.section else piece
                chunks.append(Chunk(text, current.page, current.section, "requirement", [current.req_id]))
            reqs.setdefault(current.req_id, current)
            current = None

    for page, text in pages:
        for raw in text.splitlines():
            line = raw.rstrip()
            if not line.strip():
                flush_req()
                continue
            if (h := _heading(line)) is not None:
                flush_req(); flush_prose()
                section = h[:120]
                continue
            if m := _REQ_LINE.match(line):
                flush_req(); flush_prose()
                current = Requirement(m.group("id"), m.group("text").strip(), page, section)
                continue
            if current:  # wrapped continuation of a requirement
                current.text += " " + line.strip()
                continue
            if prose_page is None:
                prose_page = page
            prose.append(line)
    flush_req(); flush_prose()
    for c in chunks:
        c.flags = detect_injection(c.text)
    return chunks, list(reqs.values())


def parse_document(filename: str, data: bytes, *, chunk_chars: int = 700, overlap: int = 100) -> ParsedDocument:
    kind, pages = parse_pages(filename, data)
    chunks, reqs = split_document(pages, chunk_chars=chunk_chars, overlap=overlap)
    if not chunks:
        raise IngestError("The document contains no text")
    return ParsedDocument(kind, len(pages) if kind == "pdf" else 1, chunks, reqs)
