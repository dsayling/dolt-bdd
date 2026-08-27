"""Stable, content-derived identifiers.

IDs are the merge keys for the JSONL files, so they must be deterministic:
the same normalized content always produces the same ID on every machine.
"""

from __future__ import annotations

import hashlib
import re


def _digest(prefix: str, content: str) -> str:
    return f"{prefix}-{hashlib.sha256(content.encode('utf-8')).hexdigest()[:12]}"


def step_id(normalized_text: str) -> str:
    """ID for a canonical step, derived from its normalized text."""
    return _digest("st", normalized_text)


def scenario_id(feature_path: str, scenario_name: str) -> str:
    """ID for a scenario, derived from its feature file path + name."""
    return _digest("sc", f"{feature_path}\x00{scenario_name}")


def glossary_id(term: str) -> str:
    """ID for a glossary term, derived from the slugified term."""
    slug = re.sub(r"[^a-z0-9]+", "-", term.strip().lower()).strip("-")
    return _digest("gl", slug)


def embedding_key(normalized_text: str, model: str) -> str:
    """Cache key for an embedding: content + model, so model swaps invalidate."""
    return _digest("em", f"{model}\x00{normalized_text}")
