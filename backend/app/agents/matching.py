"""Deterministic element-name matching shared by plan grounding and target repair."""
from __future__ import annotations

import re

_REF_IN = re.compile(r"\b([a-z]?\d*e\d+)\b")
_ROLE_PREFIX = re.compile(
    r"^(button|link|textbox|spinbutton|combobox|checkbox|radio|heading|menuitem|tab)\s*[:=]\s*", re.I)
_SELECTOR_NAME = re.compile(
    r"(?:\[\s*(?:aria-label|name|text|title|placeholder|value)\s*[*^$~]?=\s*|"
    r":(?:has-text|text|text-is)\(\s*|^text\s*=\s*)(['\"])(.+?)\1", re.I)


_PAREN = re.compile(r"\s*\([^)]*\)")


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.strip().strip("'\"").lower())


def name_score(wanted: str, label: str) -> int:
    """2 = exact, 1 = close (one contains the other and lengths are similar), 0 = no match."""
    w, l = norm(wanted), norm(label)
    if not w or not l:
        return 0
    if w == l:
        return 2
    short, long_ = sorted((w, l), key=len)
    if short in long_ and len(short) >= 0.6 * len(long_):
        return 1
    # Labels often carry a parenthetical suffix: 'Adult tickets' == 'Adult tickets ($14.00)'
    wb, lb = _PAREN.sub("", w).strip(), _PAREN.sub("", l).strip()
    if wb and wb == lb:
        return 1
    return 0


_SNAPSHOT_ID = re.compile(r"^r\d+\s*[:/]\s*(?=[a-z]?\d*e\d+)")
_REF_THEN_DESC = re.compile(r"^([a-z]?\d*e\d+)\s*[:\-\u2013]\s*(.*\D.*)$")
_ROLE_WORDS = re.compile(
    r"\b(button|link|spinbutton|textbox|text box|input|field|combobox|dropdown|checkbox|tab)\b", re.I)


def parse_target(target: str) -> tuple[str | None, str | None]:
    """Split an LLM-written target into (ref, name). Handles 'e12', 'ref=e12', 'f1e2:f1e3',
    'r6:f5e16' (snapshot id prefix), 'e12: Add button' (ref + description: both returned,
    the name is tried first because refs go stale), 'button:Add to cart', CSS-ish selectors
    and plain accessible names."""
    t = _SNAPSHOT_ID.sub("", target.strip())
    if re.fullmatch(r"[a-z]?\d*e\d+", t):
        return t, None
    m = _REF_THEN_DESC.match(t)
    if m and not _REF_IN.fullmatch(m.group(2).strip()):
        return m.group(1), m.group(2).strip()
    if "ref=" in t or re.fullmatch(r"[a-z]?\d*e\d+(\s*[:,]\s*[a-z]?\d*e\d+)+", t):
        refs = re.findall(r"ref=([a-z]?\d*e\d+)", t) or _REF_IN.findall(t)
        if refs:
            return refs[-1], None  # innermost / last-mentioned element is the intended target
    # CSS/Playwright-selector style: button[aria-label='5:15 PM'], button:has-text("Go"), text="Go"
    quoted = _SELECTOR_NAME.search(t)
    if quoted:
        return None, quoted.group(2)
    return None, _ROLE_PREFIX.sub("", t)


def name_candidates(name: str) -> list[str]:
    """Variants of an LLM-written element description to try, most specific first:
    the full text, the text without role words ('Continue button' -> 'Continue'), and each
    ' - ' separated segment ('Showtime button - 5:15 PM' -> '5:15 PM')."""
    out: list[str] = []
    for c in [name, *re.split(r"\s+[-\u2013|]\s+", name)]:
        for v in (c, _ROLE_WORDS.sub("", c)):
            v = re.sub(r"\s+", " ", v).strip(" '\"")
            if v and v not in out:
                out.append(v)
    return out


# ---- Step parsing shared by plan validation (planner) and step coverage (executor) ----------------
ACTION_STEP = re.compile(r"^\s*(click|press|tap|type|enter|fill|input|select|choose|add|submit|check|uncheck|remove|"
                         r"clear|set|spin|increase|decrease|adjust|change|pick|update)\b", re.I)
_QUOTED_ANY = re.compile(r"'([^']{1,60})'|\"([^\"]{1,60})\"")
_TYPING_START = re.compile(r"^\s*(type|enter|fill|input|write)\b", re.I)
_VALUE_LIKE = re.compile(r"^[\s\d$€£.,:%+\-]*$")


def step_element_names(step: str) -> list[str]:
    """UI element names an action step refers to (quoted), excluding typed values.

    "Type '2' into the 'Adult tickets' spinbutton" -> ['Adult tickets'] (the value '2' is not an element);
    "Verify ... 'Total: $41.50'" -> [] (not an action step: the quote is expected text, not an element).
    """
    if not ACTION_STEP.match(step):
        return []
    quoted = [a or b for a, b in _QUOTED_ANY.findall(step)]
    if _TYPING_START.match(step) and len(quoted) >= 2:
        quoted = quoted[1:]  # "type '<value>' into '<field>'"
    return [q for q in quoted if len(q.strip()) >= 2 and not _VALUE_LIKE.match(q) and "@" not in q]


# Concrete values in expected results / evidence: prices and "Label: n" pairs.
VALUE_TOKEN = re.compile(r"\$\s?\d[\d,]*(?:\.\d+)?|\b[A-Z][A-Za-z]+:\s?\$?\d+(?:\.\d+)?")


def concrete_values(text: str) -> set[str]:
    return {re.sub(r"\s+", "", t) for t in VALUE_TOKEN.findall(text or "")}
