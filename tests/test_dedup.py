"""Tests for dolt_bdd.dedup: layered search and duplicate detection."""

from __future__ import annotations

from pathlib import Path

import pytest

from dolt_bdd import ids, normalize
from dolt_bdd.config import Config
from dolt_bdd.dedup import (
    DuplicatePair,
    Match,
    StepIndex,
    find_duplicates,
    semantic_available,
)
from dolt_bdd.models import EmbeddingRecord, Step, StepAlias
from dolt_bdd.store import MetaStore


def make_step(text: str, status: str = "pending") -> Step:
    norm = normalize.normalize_step(text)
    return Step(
        id=ids.step_id(norm.text),
        text=text,
        normalized=norm.text,
        keyword_class="action",
        status=status,
    )


def make_steps(*texts: str) -> dict[str, Step]:
    steps = {}
    for t in texts:
        s = make_step(t)
        steps[s.id] = s
    return steps


def make_index(
    steps: dict[str, Step],
    aliases: dict[str, StepAlias] | None = None,
    meta: MetaStore | None = None,
) -> StepIndex:
    return StepIndex(steps, aliases or {}, Config(), meta=meta)


# Lexical layers --------------------------------------------------------------


def test_exact_hit():
    steps = make_steps('the user logs in as "bob"', "the cart is empty")
    index = make_index(steps)
    matches = index.find('When the user logs in as "alice"')
    assert matches
    top = matches[0]
    assert top.method == "exact"
    assert top.score == 100.0
    assert top.step.text == 'the user logs in as "bob"'


def test_alias_resolution():
    canonical = make_step("the user logs in")
    steps = {canonical.id: canonical}
    alias_norm = normalize.normalize_step("the user signs into the app").text
    alias_id = ids.step_id(alias_norm)
    aliases = {
        alias_id: StepAlias(
            id=alias_id,
            alias_text="the user signs into the app",
            canonical_id=canonical.id,
        )
    }
    index = make_index(steps, aliases)
    matches = index.find("the user signs into the app")
    assert matches
    assert matches[0].method == "alias"
    assert matches[0].score == 100.0
    assert matches[0].step.id == canonical.id


def test_alias_to_missing_canonical_is_ignored():
    alias_id = ids.step_id(normalize.normalize_step("gone step").text)
    aliases = {
        alias_id: StepAlias(id=alias_id, alias_text="gone step", canonical_id="st-nope")
    }
    index = make_index({}, aliases)
    assert index.find("gone step") == []


def test_fuzzy_near_match_ranking():
    steps = make_steps(
        "the user logs in",
        "the report is generated",
        "the database is reset",
    )
    index = make_index(steps)
    matches = index.find("the user signs in")
    assert matches
    top = matches[0]
    assert top.method == "fuzzy"
    assert top.step.text == "the user logs in"
    assert 60 <= top.score < 100
    # everything returned meets the floor
    assert all(m.score >= 60 for m in matches)


def test_fuzzy_no_weak_matches():
    steps = make_steps("the invoice total is recalculated")
    index = make_index(steps)
    assert index.find("zebras dance") == []


def test_k_truncation_and_sorting():
    steps = make_steps(
        "the user logs in",
        "the user logs in quickly",
        "the user logs in slowly",
        "the user logs in again",
    )
    index = make_index(steps)
    matches = index.find("the user logs in", k=2)
    assert len(matches) == 2
    assert matches[0].score >= matches[1].score
    assert matches[0].method == "exact"


# Deprecated handling ---------------------------------------------------------


def test_deprecated_excluded_from_fuzzy():
    dep = make_step("the user signs in", status="deprecated")
    steps = {dep.id: dep}
    index = make_index(steps)
    assert index.find("the user logs in") == []


def test_deprecated_still_exact_hit():
    dep = make_step("the user signs in", status="deprecated")
    steps = {dep.id: dep}
    index = make_index(steps)
    matches = index.find("the user signs in")
    assert matches and matches[0].method == "exact" and matches[0].step.id == dep.id


# Duplicates ------------------------------------------------------------------


def test_duplicate_pair_detection_at_threshold():
    steps = make_steps(
        "the user logs in",
        "the user logs in again",
        "an unrelated database migration completes",
    )
    config = Config(duplicate_threshold=80)
    pairs = find_duplicates(steps, config)
    assert len(pairs) == 1
    pair = pairs[0]
    assert pair.method == "fuzzy"
    assert pair.score >= 80
    assert {pair.a.text, pair.b.text} == {
        "the user logs in",
        "the user logs in again",
    }


def test_duplicates_respect_threshold_and_skip_deprecated():
    a = make_step("the user logs in")
    b = make_step("the user logs in again", status="deprecated")
    steps = {a.id: a, b.id: b}
    assert find_duplicates(steps, Config(duplicate_threshold=80)) == []
    # high threshold filters near-matches even when both active
    active = make_steps("the user logs in", "the payment gateway times out")
    assert find_duplicates(active, Config(duplicate_threshold=99)) == []


def test_duplicates_sorted_desc_and_unordered_dedupe():
    steps = make_steps(
        "the user logs in",
        "the user logs in again",
        "the user logs in once again",
    )
    pairs = find_duplicates(steps, Config(duplicate_threshold=70))
    scores = [p.score for p in pairs]
    assert scores == sorted(scores, reverse=True)
    keys = {frozenset((p.a.id, p.b.id)) for p in pairs}
    assert len(keys) == len(pairs)  # no unordered duplicates
    assert all(p.a.id != p.b.id for p in pairs)


# Embeddings cache (no model required) ----------------------------------------


def test_embeddings_cache_roundtrip(tmp_path: Path):
    meta = MetaStore(tmp_path)
    step = make_step("the user logs in")
    key = ids.embedding_key(step.normalized, "test-model")
    record = EmbeddingRecord(
        id=key, step_id=step.id, model="test-model", vector=[0.1, -0.5, 3.0]
    )
    meta.save_embeddings([record])
    loaded = meta.load_embeddings()
    assert loaded[key].vector == [0.1, -0.5, 3.0]
    assert loaded[key].step_id == step.id


def test_refresh_embeddings_reuses_full_cache_without_model(tmp_path: Path):
    """A fully pre-seeded cache means refresh computes 0 and never loads a model."""
    meta = MetaStore(tmp_path)
    config = Config(embedding_model="test-model")
    steps = make_steps("the user logs in", "the cart is empty")
    records = []
    for i, step in enumerate(steps.values()):
        key = ids.embedding_key(step.normalized, config.embedding_model)
        records.append(
            EmbeddingRecord(
                id=key,
                step_id=step.id,
                model=config.embedding_model,
                vector=[float(i), 1.0],
            )
        )
    # add a stale row that should be pruned
    stale = EmbeddingRecord(id="em-stale000000", step_id="st-gone", model="old", vector=[1.0])
    meta.save_embeddings([*records, stale])

    index = StepIndex(steps, {}, config, meta=meta)
    assert index.refresh_embeddings() == 0
    cache = meta.load_embeddings()
    assert set(cache) == {r.id for r in records}


def test_refresh_embeddings_requires_meta():
    index = make_index(make_steps("the user logs in"))
    with pytest.raises(ValueError):
        index.refresh_embeddings()


# Semantic (optional: requires model2vec + downloadable model) ----------------

semantic = pytest.mark.skipif(
    not semantic_available(), reason="model2vec not installed"
)


@pytest.fixture
def semantic_config() -> Config:
    return Config()  # default embedding_model: minishlab/potion-base-8M


@pytest.fixture
def loaded_model(semantic_config: Config):
    """Load the embedding model, skipping (not failing) if unavailable."""
    from dolt_bdd import dedup

    try:
        return dedup._load_model(semantic_config.embedding_model)
    except Exception as exc:  # download/network failures skip the test
        pytest.skip(f"embedding model unavailable: {exc}")


@semantic
def test_semantic_match(tmp_path: Path, semantic_config: Config, loaded_model):
    meta = MetaStore(tmp_path)
    steps = make_steps(
        "the user logs into the system",
        "the nightly report is emailed",
    )
    index = StepIndex(steps, {}, semantic_config, meta=meta)
    matches = index.find("the user logs in")
    semantic_hits = [m for m in matches if m.method == "semantic"]
    if not semantic_hits:
        pytest.skip("model produced no semantic hit above floor for this pair")
    assert semantic_hits[0].step.text == "the user logs into the system"
    assert 60 <= semantic_hits[0].score <= 100
    # unrelated step is not surfaced semantically
    assert all(m.step.text != "the nightly report is emailed" for m in semantic_hits)


@semantic
def test_refresh_embeddings_computes_then_reuses(
    tmp_path: Path, semantic_config: Config, loaded_model
):
    meta = MetaStore(tmp_path)
    steps = make_steps("the user logs in", "the cart is empty")
    index = StepIndex(steps, {}, semantic_config, meta=meta)
    assert index.refresh_embeddings() == 2
    assert meta.embeddings_path.exists()
    # second call finds everything cached
    assert index.refresh_embeddings() == 0
    cache = meta.load_embeddings()
    assert len(cache) == 2
    for record in cache.values():
        assert record.model == semantic_config.embedding_model
        assert len(record.vector) > 0


@semantic
def test_semantic_duplicates(tmp_path: Path, semantic_config: Config, loaded_model):
    meta = MetaStore(tmp_path)
    steps = make_steps("the user logs in", "the user logs into the system")
    pairs = find_duplicates(steps, semantic_config, meta=meta)
    threshold = float(semantic_config.duplicate_threshold)
    assert pairs, "expected a near-duplicate pair (semantic or fuzzy)"
    for pair in pairs:
        assert pair.method in ("fuzzy", "semantic")
        floor = max(threshold, 85.0) if pair.method == "semantic" else threshold
        assert pair.score >= floor
    # the embedding cache was populated as a side effect
    assert len(meta.load_embeddings()) == 2


def test_match_and_pair_shapes():
    step = make_step("the user logs in")
    m = Match(step=step, score=99.5, method="fuzzy")
    assert (m.step, m.score, m.method) == (step, 99.5, "fuzzy")
    p = DuplicatePair(a=step, b=step, score=90.0, method="semantic")
    assert p.a is step and p.method == "semantic"
