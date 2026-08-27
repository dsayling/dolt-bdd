"""Step-implementation scanner contract.

The core is runner-agnostic: anything that can enumerate step implementations
as (pattern, kind, location) can bind steps to automation. Scanners ship
in-tree for pytest-bdd and behave; third parties register via the
`dolt_bdd.scanners` entry-point group.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from importlib.metadata import entry_points
from pathlib import Path
from typing import Iterator, Protocol, runtime_checkable

from ..normalize import normalize_step


@dataclass
class StepImplementation:
    """One step binding discovered in code."""

    scanner: str
    pattern: str  # pattern exactly as written in code
    kind: str  # "literal" | "parse" | "regex"
    path: str  # repo-relative path
    line: int
    step_type: str | None = None  # "given" | "when" | "then" | None (generic @step)


@runtime_checkable
class StepScanner(Protocol):
    """Implementations must expose `name` and `scan`."""

    name: str

    def scan(self, repo_root: Path) -> Iterator[StepImplementation]:
        """Yield every step implementation found under repo_root."""
        ...


def load_scanners(names: list[str]) -> list[StepScanner]:
    """Instantiate scanners by name from the dolt_bdd.scanners entry-point group."""
    available = {ep.name: ep for ep in entry_points(group="dolt_bdd.scanners")}
    scanners: list[StepScanner] = []
    for name in names:
        ep = available.get(name)
        if ep is None:
            raise KeyError(
                f"unknown scanner {name!r}; available: {sorted(available)}"
            )
        scanners.append(ep.load()())
    return scanners


_SLOT_TOKENS = frozenset({"{string}", "{number}", "{param}"})


def normalized_equivalent(a: str, b: str) -> bool:
    """Token-wise equality of two normalized step texts, where {param} (an
    unexpanded Scenario Outline placeholder, type unknowable) matches any slot."""
    ta, tb = a.split(" "), b.split(" ")
    if len(ta) != len(tb):
        return False
    for x, y in zip(ta, tb):
        if x == y:
            continue
        if x in _SLOT_TOKENS and y in _SLOT_TOKENS and "{param}" in (x, y):
            continue
        return False
    return True


def implementation_matches(impl: StepImplementation, raw_text: str) -> bool:
    """Does this implementation bind the given (keyword-stripped) step text?

    - literal: exact text match
    - parse:   normalized-form equivalence (parse braces and literal values both
               normalize to typed slots; outline {param} slots match any type)
    - regex:   re.fullmatch against the raw text
    """
    if impl.kind == "literal":
        return impl.pattern.strip() == raw_text.strip()
    if impl.kind == "parse":
        return normalized_equivalent(
            normalize_step(impl.pattern).text, normalize_step(raw_text).text
        )
    if impl.kind == "regex":
        pattern = impl.pattern
        # tolerate anchors already present in the pattern
        if pattern.startswith("^"):
            pattern = pattern[1:]
        if pattern.endswith("$"):
            pattern = pattern[:-1]
        try:
            return re.fullmatch(pattern, raw_text.strip()) is not None
        except re.error:
            return False
    return False


def normalized_pattern(impl: StepImplementation) -> str:
    """Normalized form of an implementation's pattern, for indexing/joins.

    Regex patterns have no faithful normalized form; they are matched
    dynamically via implementation_matches instead. We still produce a
    best-effort form (named groups -> {string}) so regex impls are searchable.
    """
    if impl.kind == "regex":
        text = re.sub(r"\((?:\?P<[^>]+>)?[^)]*\)", '"x"', impl.pattern)
        text = text.strip("^$")
        text = re.sub(r"\\[dws][+*]?", "0", text)
        return normalize_step(text).text
    return normalize_step(impl.pattern).text
