"""Deterministic parsing of Playwright MCP accessibility snapshots.

Used for grounding: structured discovery data comes from what the browser
actually rendered, not from the LLM's recollection of it.
"""
from __future__ import annotations

import re
from urllib.parse import urljoin

from app.agents.schemas import PageElement, PageInfo

_URL = re.compile(r"^- Page URL: (.+)$", re.M)
_TITLE = re.compile(r"^- Page Title: (.*)$", re.M)
_LINE = re.compile(r'^\s*- (link|button|textbox|combobox|checkbox|radio|heading|searchbox|spinbutton)'
                   r'(?: "((?:[^"\\]|\\.)*)")?')
_TEXT = re.compile(r'^\s*- (?:paragraph|text|status|cell|listitem|strong|generic)(?: \[[^\]]*\])*: "?(.+?)"?\s*$')
_HREF = re.compile(r'^\s*- /url: "?([^"]*)"?\s*$')


def page_meta(text: str) -> tuple[str | None, str]:
    u, t = _URL.search(text), _TITLE.search(text)
    return (u.group(1).strip() if u else None), (t.group(1).strip() if t else "")


def visible_texts(text: str, limit: int = 30) -> list[str]:
    """Short text/status lines of a snapshot: compact evidence for the verdict judge."""
    out: list[str] = []
    for line in text.splitlines():
        if (t := _TEXT.match(line)) and t.group(1).strip() not in out:
            out.append(t.group(1).strip()[:160])
        elif (m := _LINE.match(line)) and m.group(1) == "heading" and m.group(2):
            out.append(f"# {m.group(2)}")
    return out[:limit]


def has_snapshot(text: str) -> bool:
    return "```yaml" in text


def parse_snapshot(text: str) -> PageInfo | None:
    url, title = page_meta(text)
    if not url or not has_snapshot(text):
        return None
    info = PageInfo(url=url, title=title)
    last_link: PageElement | None = None
    for line in text.splitlines():
        if m := _HREF.match(line):
            if last_link is not None:
                last_link.url = urljoin(url, m.group(1)) if m.group(1) else url
                last_link = None
            continue
        if (t := _TEXT.match(line)) and len(info.texts) < 20:
            txt = t.group(1).strip()
            if 1 < len(txt) <= 160 and txt not in info.texts:
                info.texts.append(txt)
        m = _LINE.match(line)
        if not m:
            continue
        role, name = m.group(1), (m.group(2) or "").replace('\\"', '"')
        if role == "link":
            last_link = PageElement(role="link", name=name)
            info.links.append(last_link)
        elif role == "button":
            info.buttons.append(name)
        elif role == "heading":
            info.headings.append(name)
        else:
            info.inputs.append(f"{role}: {name}" if name else role)
    if "404" in title or "Error response" in title or "File not found" in text[:2000]:
        info.status_note = "Page appears to be an error page (HTTP 404/err)"
    return info
