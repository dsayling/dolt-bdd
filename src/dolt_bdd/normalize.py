"""Step text normalization.

Normalization maps a raw Gherkin step line (or a parse-style step pattern) to a
canonical form where concrete values become typed slots. Two steps that differ
only in literal values, casing, or whitespace normalize identically, which is
what makes step IDs stable and lexical dedup deterministic.

Slot tokens: {string}, {number}, {param}

Replacement order matters:
1. brace slots ({count:d} in parse patterns) -> typed slot
2. quoted literals ("bob", 'bob')            -> {string}
   (a quoted brace slot like "{username}" collapses to {string}, which is how
   parse patterns line up with literal step text)
3. outline params (<username>)               -> {param}
4. bare numbers (42, -3.14)                  -> {number}
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

STEP_KEYWORDS = ("given", "when", "then", "and", "but", "*")

_BRACE_RE = re.compile(r"\{([^{}]*)\}")
_QUOTED_RE = re.compile(r'"[^"]*"|\'[^\']*\'')
_OUTLINE_RE = re.compile(r"<[^<>\s]+>")
_NUMBER_RE = re.compile(r"(?<![\w{<.-])-?\d+(?:\.\d+)?(?![\w}>.])")

_NUMERIC_SPECS = frozenset("dnfgeb" "o" "x")  # parse() numeric conversion types


@dataclass
class Slot:
    """One extracted parameter slot from a step."""

    index: int
    type: str  # "string" | "number" | "param"
    raw: str  # the original text that occupied the slot


@dataclass
class NormalizedStep:
    text: str
    slots: list[Slot] = field(default_factory=list)


def strip_keyword(text: str) -> str:
    """Remove a leading Gherkin keyword (Given/When/Then/And/But/*) if present."""
    stripped = text.strip()
    lowered = stripped.lower()
    for kw in STEP_KEYWORDS:
        if lowered.startswith(kw) and (len(stripped) == len(kw) or stripped[len(kw)].isspace()):
            return stripped[len(kw):].strip()
    return stripped


def _brace_slot_type(spec: str) -> str:
    # spec is the text inside {...}; e.g. "count:d", "username", ":d", ""
    if ":" in spec:
        conversion = spec.rsplit(":", 1)[1]
        if conversion and conversion[0] in _NUMERIC_SPECS:
            return "number"
    return "string"


def normalize_step(text: str) -> NormalizedStep:
    """Normalize a raw step line or parse-style pattern. Keyword prefixes are stripped."""
    working = strip_keyword(text)
    slots: list[Slot] = []

    def record(slot_type: str):
        def sub(m: re.Match) -> str:
            slots.append(Slot(index=len(slots), type=slot_type, raw=m.group(0)))
            return f"\x00{slot_type}\x00"

        return sub

    def sub_brace(m: re.Match) -> str:
        slot_type = _brace_slot_type(m.group(1))
        slots.append(Slot(index=len(slots), type=slot_type, raw=m.group(0)))
        return f"\x00{slot_type}\x00"

    working = _BRACE_RE.sub(sub_brace, working)
    # A quoted region that is exactly a slot sentinel collapses to {string}
    working = _QUOTED_RE.sub(record("string"), working)
    working = _OUTLINE_RE.sub(record("param"), working)
    working = _NUMBER_RE.sub(record("number"), working)

    working = working.lower()
    working = re.sub(r"\s+", " ", working).strip()
    working = working.rstrip(".:;")
    # Restore sentinels as visible slot tokens. A quoted sentinel ("\x00string\x00")
    # was already swallowed by the quote pass; remaining sentinels become tokens.
    working = re.sub(r"\x00(string|number|param)\x00", lambda m: "{%s}" % m.group(1), working)

    # De-duplicate nested slots: quoting a brace slot records two Slot entries
    # for one visible token; keep the slot list aligned with visible tokens.
    visible = working.count("{string}") + working.count("{number}") + working.count("{param}")
    if len(slots) > visible:
        deduped: list[Slot] = []
        for slot in slots:
            if deduped and "\x00" in slot.raw:
                # this slot's raw text contains an earlier sentinel: it wraps the
                # previous slot (quoted brace); replace rather than append
                inner = deduped.pop()
                slot = Slot(index=len(deduped), type=slot.type, raw=inner.raw)
            deduped.append(slot)
        slots = [Slot(index=i, type=s.type, raw=s.raw) for i, s in enumerate(deduped)]

    return NormalizedStep(text=working, slots=slots)


def keyword_class(keyword: str, previous: str | None = None) -> str:
    """Map a Gherkin keyword to its semantic class: context | action | outcome.

    And/But/* inherit from the previous step's class (defaulting to context).
    """
    kw = keyword.strip().lower().rstrip(":")
    if kw == "given":
        return "context"
    if kw == "when":
        return "action"
    if kw == "then":
        return "outcome"
    return previous or "context"
