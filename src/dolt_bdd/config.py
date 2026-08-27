"""Repo discovery and .bdd/config.toml handling."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .store import BDD_DIR

CONFIG_FILE = "config.toml"

DEFAULT_CONFIG_TOML = """\
# dolt-bdd configuration
features_dir = "features"
scanners = ["pytest-bdd", "behave"]
# Local embedding model for semantic matching (requires `dolt-bdd[semantic]`)
embedding_model = "minishlab/potion-base-8M"
# Fuzzy-match score (0-100) at or above which two steps are flagged as near-duplicates
duplicate_threshold = 82
"""


@dataclass
class Config:
    features_dir: str = "features"
    scanners: list[str] = field(default_factory=lambda: ["pytest-bdd", "behave"])
    embedding_model: str = "minishlab/potion-base-8M"
    duplicate_threshold: int = 82


def find_repo_root(start: Path | None = None) -> Path | None:
    """Walk up from `start` looking for a .bdd/ dir, falling back to .git/."""
    current = (start or Path.cwd()).resolve()
    git_root = None
    for candidate in (current, *current.parents):
        if (candidate / BDD_DIR).is_dir():
            return candidate
        if git_root is None and (candidate / ".git").exists():
            git_root = candidate
    return git_root


def load_config(repo_root: Path) -> Config:
    path = repo_root / BDD_DIR / CONFIG_FILE
    if not path.exists():
        return Config()
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    known = {k: v for k, v in data.items() if k in Config.__dataclass_fields__}
    return Config(**known)
