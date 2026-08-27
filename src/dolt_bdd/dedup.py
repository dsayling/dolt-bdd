"""Layered step search and near-duplicate detection.

Powers `bdd find-step` (exact -> alias -> fuzzy -> semantic) and `bdd lint`
(near-duplicate report). Semantic matching is optional: it activates only when
the `semantic` extra (model2vec) is installed AND a MetaStore is provided to
persist the embedding cache.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

from rapidfuzz import fuzz, process

from . import ids, normalize
from .config import Config
from .models import EmbeddingRecord, Step, StepAlias
from .store import MetaStore

FUZZY_MIN_SCORE = 60.0
SEMANTIC_MIN_SCORE = 60.0
SEMANTIC_DUPLICATE_FLOOR = 85.0

_MODEL_CACHE: dict[str, Any] = {}


def semantic_available() -> bool:
    """True iff the optional model2vec dependency imports."""
    try:
        import model2vec  # noqa: F401
    except ImportError:
        return False
    return True


def _load_model(model_name: str) -> Any:
    """Load (and module-level cache) a model2vec StaticModel."""
    if model_name not in _MODEL_CACHE:
        import os

        os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
        try:
            from model2vec import StaticModel
        except ImportError as exc:  # pragma: no cover - depends on extras
            raise RuntimeError(
                "semantic matching unavailable: install dolt-bdd[semantic]"
            ) from exc
        _MODEL_CACHE[model_name] = StaticModel.from_pretrained(model_name)
    return _MODEL_CACHE[model_name]


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _fuzzy_score(a: str, b: str) -> float:
    """Blended lexical similarity, 0-100."""
    return 0.5 * fuzz.token_set_ratio(a, b) + 0.5 * fuzz.ratio(a, b)


_SLOT_BLIND_RE = re.compile(r"\{(?:string|number|param)\}")


def slot_blind(normalized: str) -> str:
    """Normalized text with slot types erased: 'adds {string} to' == 'adds {param} to'.

    Two steps identical modulo slot type are the same step shape (typically a
    Scenario Outline placeholder vs a quoted literal) — the highest-confidence
    duplicate class after exact, detected deterministically, no fuzz involved.
    """
    return _SLOT_BLIND_RE.sub("{_}", normalized)


@dataclass
class Match:
    step: Step
    score: float  # 0-100
    method: str  # "exact" | "alias" | "slot" | "fuzzy" | "semantic"


@dataclass
class DuplicatePair:
    a: Step
    b: Step
    score: float
    method: str


def _ensure_embeddings(
    steps: list[Step], model_name: str, meta: MetaStore
) -> tuple[dict[str, list[float]], int]:
    """Return {step.id: vector} for `steps`, computing & persisting missing ones.

    Returns (vectors_by_step_id, newly_computed_count).
    """
    cache = meta.load_embeddings()
    vectors: dict[str, list[float]] = {}
    missing: list[Step] = []
    for step in steps:
        key = ids.embedding_key(step.normalized, model_name)
        record = cache.get(key)
        if record is not None:
            vectors[step.id] = record.vector
        else:
            missing.append(step)

    if missing:
        model = _load_model(model_name)
        embedded = model.encode([s.normalized for s in missing])
        for step, vec in zip(missing, embedded):
            vector = [float(x) for x in vec]
            vectors[step.id] = vector
            key = ids.embedding_key(step.normalized, model_name)
            cache[key] = EmbeddingRecord(
                id=key, step_id=step.id, model=model_name, vector=vector
            )
        meta.save_embeddings(cache.values())

    return vectors, len(missing)


class StepIndex:
    """Layered search over the canonical step registry."""

    def __init__(
        self,
        steps: dict[str, Step],
        aliases: dict[str, StepAlias],
        config: Config,
        meta: MetaStore | None = None,
    ):
        self.steps = steps
        self.aliases = aliases
        self.config = config
        self.meta = meta

    def _semantic_enabled(self) -> bool:
        return self.meta is not None and semantic_available()

    def find(self, query_text: str, k: int = 10) -> list[Match]:
        """Search for `query_text`: exact -> alias -> fuzzy -> semantic.

        Results are merged per step (best-scoring method wins), sorted by score
        descending, truncated to `k`. Deprecated steps only appear for exact or
        alias hits.
        """
        normalized = normalize.normalize_step(query_text).text
        query_id = ids.step_id(normalized)
        matches: dict[str, Match] = {}

        def offer(step: Step, score: float, method: str) -> None:
            existing = matches.get(step.id)
            if existing is None or score > existing.score:
                matches[step.id] = Match(step=step, score=score, method=method)

        # exact
        if query_id in self.steps:
            offer(self.steps[query_id], 100.0, "exact")

        # alias
        alias = self.aliases.get(query_id)
        if alias is not None:
            canonical = self.steps.get(alias.canonical_id)
            if canonical is not None:
                offer(canonical, 100.0, "alias")

        active = [s for s in self.steps.values() if s.status != "deprecated"]

        # slot-blind: same shape, different slot type (outline param vs literal)
        query_blind = slot_blind(normalized)
        for step in active:
            if step.id != query_id and slot_blind(step.normalized) == query_blind:
                offer(step, 99.0, "slot")

        # fuzzy
        for step in active:
            score = _fuzzy_score(normalized, step.normalized)
            if score >= FUZZY_MIN_SCORE:
                offer(step, score, "fuzzy")

        # semantic
        if self._semantic_enabled() and active:
            assert self.meta is not None
            model_name = self.config.embedding_model
            vectors, _ = _ensure_embeddings(active, model_name, self.meta)
            model = _load_model(model_name)
            query_vec = [float(x) for x in model.encode([normalized])[0]]
            for step in active:
                score = _cosine(query_vec, vectors[step.id]) * 100.0
                if score >= SEMANTIC_MIN_SCORE:
                    offer(step, score, "semantic")

        # ties: an active step (e.g. the alias's canonical target) outranks a
        # deprecated one, so redirects appear above the phrasing they retired
        ranked = sorted(
            matches.values(), key=lambda m: (-m.score, m.step.status == "deprecated")
        )
        return ranked[:k]

    def refresh_embeddings(self) -> int:
        """Compute & persist embeddings for all steps missing from the cache.

        Also prunes cache rows that no longer match any current step + the
        configured model. Returns the number of embeddings computed.
        """
        if self.meta is None:
            raise ValueError("refresh_embeddings requires a MetaStore")
        model_name = self.config.embedding_model
        steps = list(self.steps.values())
        _, computed = _ensure_embeddings(steps, model_name, self.meta)

        valid_keys = {ids.embedding_key(s.normalized, model_name) for s in steps}
        cache = self.meta.load_embeddings()
        pruned = {k: v for k, v in cache.items() if k in valid_keys}
        if len(pruned) != len(cache):
            self.meta.save_embeddings(pruned.values())
        return computed


def find_duplicates(
    steps: dict[str, Step], config: Config, meta: MetaStore | None = None
) -> list[DuplicatePair]:
    """Report near-duplicate step pairs.

    Fuzzy pairs score at/above config.duplicate_threshold; when semantic
    matching is available (model2vec installed and `meta` given), semantic
    pairs at cosine*100 >= max(threshold, 85) are included too. Pairs are
    unordered-deduped, deprecated steps skipped, sorted by score descending.
    """
    active = [s for s in steps.values() if s.status != "deprecated"]
    pairs: dict[frozenset[str], DuplicatePair] = {}

    def offer(a: Step, b: Step, score: float, method: str) -> None:
        key = frozenset((a.id, b.id))
        existing = pairs.get(key)
        if existing is None or score > existing.score:
            pairs[key] = DuplicatePair(a=a, b=b, score=score, method=method)

    threshold = float(config.duplicate_threshold)

    # slot-blind: deterministic same-shape pairs, regardless of threshold
    by_shape: dict[str, list[Step]] = {}
    for step in active:
        by_shape.setdefault(slot_blind(step.normalized), []).append(step)
    for shaped in by_shape.values():
        for i in range(len(shaped)):
            for j in range(i + 1, len(shaped)):
                a, b = shaped[i], shaped[j]
                # same shape bound to the same implementation is legitimate
                # (outline placeholder vs literal value), not drift
                if a.impl is not None and a.impl == b.impl:
                    continue
                offer(a, b, 99.0, "slot")

    # fuzzy: vectorized all-pairs distance matrices, then blend
    texts = [s.normalized for s in active]
    if len(active) >= 2:
        token_set = process.cdist(texts, texts, scorer=fuzz.token_set_ratio)
        ratio = process.cdist(texts, texts, scorer=fuzz.ratio)
        for i in range(len(active)):
            for j in range(i + 1, len(active)):
                score = 0.5 * float(token_set[i][j]) + 0.5 * float(ratio[i][j])
                if score >= threshold:
                    offer(active[i], active[j], score, "fuzzy")

    # semantic
    if meta is not None and semantic_available() and len(active) >= 2:
        semantic_threshold = max(threshold, SEMANTIC_DUPLICATE_FLOOR)
        vectors, _ = _ensure_embeddings(active, config.embedding_model, meta)
        for i in range(len(active)):
            vi = vectors[active[i].id]
            for j in range(i + 1, len(active)):
                score = _cosine(vi, vectors[active[j].id]) * 100.0
                if score >= semantic_threshold:
                    offer(active[i], active[j], score, "semantic")

    return sorted(pairs.values(), key=lambda p: -p.score)
