"""JSONL canonical store under .bdd/meta/.

These files are the git-committed source of truth for everything not living in
.feature files. Rules that keep them merge-friendly (the beads pattern):
- one record per line, JSON with sorted keys
- lines sorted by record id
- atomic writes (temp file + rename)
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Iterable

from .models import EmbeddingRecord, GlossaryTerm, Step, StepAlias

BDD_DIR = ".bdd"
META_DIR = "meta"

STEPS_FILE = "steps.jsonl"
ALIASES_FILE = "aliases.jsonl"
GLOSSARY_FILE = "glossary.jsonl"
EMBEDDINGS_FILE = "embeddings.jsonl"


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def write_jsonl(path: Path, rows: Iterable[dict[str, Any]], key: str = "id") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(rows, key=lambda r: str(r.get(key, "")))
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            for row in ordered:
                f.write(json.dumps(row, sort_keys=True, ensure_ascii=False))
                f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


class MetaStore:
    """Typed access to the JSONL files in <repo>/.bdd/meta/."""

    def __init__(self, repo_root: Path):
        self.repo_root = Path(repo_root)
        self.meta_dir = self.repo_root / BDD_DIR / META_DIR

    # paths
    @property
    def steps_path(self) -> Path:
        return self.meta_dir / STEPS_FILE

    @property
    def aliases_path(self) -> Path:
        return self.meta_dir / ALIASES_FILE

    @property
    def glossary_path(self) -> Path:
        return self.meta_dir / GLOSSARY_FILE

    @property
    def embeddings_path(self) -> Path:
        return self.meta_dir / EMBEDDINGS_FILE

    # steps
    def load_steps(self) -> dict[str, Step]:
        return {r["id"]: Step.from_row(r) for r in read_jsonl(self.steps_path)}

    def save_steps(self, steps: Iterable[Step]) -> None:
        write_jsonl(self.steps_path, (s.to_row() for s in steps))

    # aliases
    def load_aliases(self) -> dict[str, StepAlias]:
        return {r["id"]: StepAlias.from_row(r) for r in read_jsonl(self.aliases_path)}

    def save_aliases(self, aliases: Iterable[StepAlias]) -> None:
        write_jsonl(self.aliases_path, (a.to_row() for a in aliases))

    # glossary
    def load_glossary(self) -> dict[str, GlossaryTerm]:
        return {r["id"]: GlossaryTerm.from_row(r) for r in read_jsonl(self.glossary_path)}

    def save_glossary(self, terms: Iterable[GlossaryTerm]) -> None:
        write_jsonl(self.glossary_path, (t.to_row() for t in terms))

    # embeddings
    def load_embeddings(self) -> dict[str, EmbeddingRecord]:
        return {r["id"]: EmbeddingRecord.from_row(r) for r in read_jsonl(self.embeddings_path)}

    def save_embeddings(self, records: Iterable[EmbeddingRecord]) -> None:
        write_jsonl(self.embeddings_path, (r.to_row() for r in records))
