"""Core record types.

Steps, aliases, glossary terms, and embeddings are canonical in JSONL under
.bdd/meta/ (merge-friendly, committed to git). Features and scenarios are
derived purely from .feature files and are never persisted to JSONL — only to
the local Dolt index.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

STEP_STATUSES = ("pending", "implemented", "deprecated")


@dataclass
class ImplRef:
    """Pointer to the code that implements a step."""

    scanner: str  # e.g. "pytest-bdd", "behave"
    pattern: str  # the pattern as written in code
    kind: str  # "literal" | "parse" | "regex"
    path: str  # repo-relative file path
    line: int


@dataclass
class Step:
    """A canonical step definition (one row in steps.jsonl)."""

    id: str
    text: str  # canonical human-readable form (first-seen raw text, keyword stripped)
    normalized: str
    keyword_class: str  # context | action | outcome
    status: str = "pending"
    slots: list[dict[str, Any]] = field(default_factory=list)  # [{index, type}]
    impl: dict[str, Any] | None = None  # asdict(ImplRef) when implemented
    tags: list[str] = field(default_factory=list)
    notes: str = ""
    created_at: str = ""  # ISO 8601 UTC

    def to_row(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "Step":
        return cls(**{k: v for k, v in row.items() if k in cls.__dataclass_fields__})


@dataclass
class StepAlias:
    """Maps a retired/duplicate step phrasing to its canonical survivor."""

    id: str  # step_id of the alias phrasing (normalized alias text)
    alias_text: str
    canonical_id: str
    reason: str = ""
    created_at: str = ""

    def to_row(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "StepAlias":
        return cls(**{k: v for k, v in row.items() if k in cls.__dataclass_fields__})


@dataclass
class GlossaryTerm:
    """A domain definition captured during authoring (human or agent session)."""

    id: str
    term: str
    definition: str
    examples: list[str] = field(default_factory=list)
    related: list[str] = field(default_factory=list)  # other glossary ids or terms
    source: str = ""  # where this came from (session, PR, person)
    created_at: str = ""
    updated_at: str = ""

    def to_row(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "GlossaryTerm":
        return cls(**{k: v for k, v in row.items() if k in cls.__dataclass_fields__})


@dataclass
class EmbeddingRecord:
    """Cached embedding vector, keyed by content+model (see ids.embedding_key)."""

    id: str
    step_id: str
    model: str
    vector: list[float] = field(default_factory=list)

    def to_row(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "EmbeddingRecord":
        return cls(**{k: v for k, v in row.items() if k in cls.__dataclass_fields__})


# Derived (never in JSONL) ----------------------------------------------------


@dataclass
class ScenarioStep:
    """One step line inside a scenario, linked to its canonical step."""

    position: int
    keyword: str
    keyword_class: str
    raw_text: str  # keyword-stripped original text
    step_id: str


@dataclass
class Scenario:
    id: str
    feature_path: str
    name: str
    kind: str  # "scenario" | "scenario_outline"
    tags: list[str] = field(default_factory=list)
    steps: list[ScenarioStep] = field(default_factory=list)


@dataclass
class Feature:
    path: str  # repo-relative
    name: str
    description: str = ""
    tags: list[str] = field(default_factory=list)
    scenarios: list[Scenario] = field(default_factory=list)
    background_steps: list[ScenarioStep] = field(default_factory=list)
