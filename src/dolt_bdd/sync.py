"""Reconciliation engine: features + JSONL -> steps.jsonl + Dolt index."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import config as config_mod
from .dolt import DoltDB, sql_quote
from .features import parse_all_features
from .models import Feature, ImplRef, Step
from .normalize import normalize_step
from .scanners.base import (
    StepImplementation,
    implementation_matches,
    load_scanners,
    normalized_pattern,
)
from .store import BDD_DIR, MetaStore


@dataclass
class SyncReport:
    features_count: int = 0
    scenarios_count: int = 0
    steps_total: int = 0
    steps_new: list[str] = field(default_factory=list)
    steps_implemented: int = 0
    steps_pending: int = 0
    unreferenced_step_ids: list[str] = field(default_factory=list)
    aliased_usages: list[tuple[str, str, str]] = field(default_factory=list)
    dolt_updated: bool = False


@dataclass
class VerifyReport:
    clean: bool = True
    messages: list[str] = field(default_factory=list)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _load_scanners_graceful(names: list[str]) -> list:
    """Load configured scanners one at a time, skipping any that are missing
    or broken (scanner modules may be authored in parallel with this one)."""
    scanners = []
    for name in names:
        try:
            scanners.extend(load_scanners([name]))
        except Exception:
            continue
    return scanners


def _reconcile(
    repo_root: Path,
    scanners: list | None,
) -> tuple[list[Feature], MetaStore, list[Step], SyncReport]:
    """Shared logic for sync steps a-e. Pure computation, no writes."""
    cfg = config_mod.load_config(repo_root)
    store = MetaStore(repo_root)
    features = parse_all_features(repo_root, cfg.features_dir)
    if scanners is None:
        scanners = _load_scanners_graceful(cfg.scanners)

    existing = store.load_steps()
    aliases = store.load_aliases()

    # step_id -> every raw text that references it (scenario + background steps)
    referencing: dict[str, list] = {}
    report = SyncReport(features_count=len(features))
    for feature in features:
        for step in feature.background_steps:
            referencing.setdefault(step.step_id, []).append(step)
        for scenario in feature.scenarios:
            report.scenarios_count += 1
            for step in scenario.steps:
                referencing.setdefault(step.step_id, []).append(step)
                alias = aliases.get(step.step_id)
                if alias is not None:
                    report.aliased_usages.append((scenario.id, alias.id, alias.canonical_id))

    # c. reconcile referenced step ids against JSONL
    merged: dict[str, Step] = {}
    for step_id, refs in referencing.items():
        if step_id in existing:
            merged[step_id] = existing[step_id]
        else:
            first = refs[0]
            normalized = normalize_step(first.raw_text)
            merged[step_id] = Step(
                id=step_id,
                text=first.raw_text,
                normalized=normalized.text,
                keyword_class=first.keyword_class,
                status="pending",
                slots=[{"index": s.index, "type": s.type} for s in normalized.slots],
                created_at=_utc_now(),
            )
            report.steps_new.append(step_id)
    for step_id, step in existing.items():
        if step_id not in merged:
            merged[step_id] = step
            report.unreferenced_step_ids.append(step_id)

    # d. implementation binding
    impls: list[StepImplementation] = []
    for scanner in scanners:
        impls.extend(scanner.scan(repo_root))

    for step in merged.values():
        binding = None
        for impl in impls:
            if normalized_pattern(impl) == step.normalized or any(
                implementation_matches(impl, ref.raw_text)
                for ref in referencing.get(step.id, [])
            ):
                binding = impl
                break
        if binding is not None:
            step.status = "implemented"
            step.impl = asdict(
                ImplRef(
                    scanner=binding.scanner,
                    pattern=binding.pattern,
                    kind=binding.kind,
                    path=binding.path,
                    line=binding.line,
                )
            )
        elif step.status == "implemented":
            step.status = "pending"
            step.impl = None

    report.steps_total = len(merged)
    report.steps_implemented = sum(1 for s in merged.values() if s.status == "implemented")
    report.steps_pending = sum(1 for s in merged.values() if s.status == "pending")
    report.steps_new.sort()
    report.unreferenced_step_ids.sort()

    steps = sorted(merged.values(), key=lambda s: s.id)
    return features, store, steps, report


def sync(repo_root: Path, *, use_dolt: bool = True, scanners: list | None = None) -> SyncReport:
    features, store, steps, report = _reconcile(repo_root, scanners)
    store.save_steps(steps)

    if use_dolt:
        db = DoltDB(repo_root / BDD_DIR / "dolt")
        db.initialize()
        _rebuild_dolt(db, features, steps, store)
        db.commit("bdd sync")
        report.dolt_updated = True
    return report


def _rebuild_dolt(db: DoltDB, features: list[Feature], steps: list[Step], store: MetaStore) -> None:
    statements: list[str] = [
        f"DELETE FROM {t}"
        for t in ("features", "scenarios", "scenario_steps", "steps", "step_aliases", "glossary")
    ]

    def insert(table: str, columns: tuple[str, ...], rows: list[tuple]) -> None:
        if not rows:
            return
        values = ", ".join("(" + ", ".join(sql_quote(v) for v in row) + ")" for row in rows)
        statements.append(f"INSERT INTO {table} ({', '.join(columns)}) VALUES {values}")

    insert(
        "features",
        ("path", "name", "description", "tags"),
        [(f.path, f.name, f.description, f.tags) for f in features],
    )
    insert(
        "scenarios",
        ("id", "feature_path", "name", "kind", "tags"),
        [(s.id, s.feature_path, s.name, s.kind, s.tags) for f in features for s in f.scenarios],
    )
    insert(
        "scenario_steps",
        ("scenario_id", "position", "keyword", "keyword_class", "raw_text", "step_id"),
        [
            (s.id, st.position, st.keyword, st.keyword_class, st.raw_text, st.step_id)
            for f in features
            for s in f.scenarios
            for st in s.steps
        ],
    )
    insert(
        "steps",
        ("id", "text", "normalized", "keyword_class", "status", "slots", "impl", "tags", "notes", "created_at"),
        [
            (s.id, s.text, s.normalized, s.keyword_class, s.status, s.slots, s.impl, s.tags, s.notes, s.created_at)
            for s in steps
        ],
    )
    insert(
        "step_aliases",
        ("id", "alias_text", "canonical_id", "reason", "created_at"),
        [
            (a.id, a.alias_text, a.canonical_id, a.reason, a.created_at)
            for a in store.load_aliases().values()
        ],
    )
    insert(
        "glossary",
        ("id", "term", "definition", "examples", "related", "source", "created_at", "updated_at"),
        [
            (g.id, g.term, g.definition, g.examples, g.related, g.source, g.created_at, g.updated_at)
            for g in store.load_glossary().values()
        ],
    )
    # One subprocess call for the whole rebuild.
    db.execute(";\n".join(statements))


def verify(repo_root: Path, *, scanners: list | None = None) -> VerifyReport:
    """Diff what steps.jsonl WOULD be against what is on disk. Never writes."""
    _, store, computed, _ = _reconcile(repo_root, scanners)
    on_disk = store.load_steps()

    report = VerifyReport()
    computed_by_id = {s.id: s for s in computed}

    for step_id in sorted(set(computed_by_id) - set(on_disk)):
        report.messages.append(
            f"step added: {step_id} ({computed_by_id[step_id].text!r}) missing from steps.jsonl"
        )
    for step_id in sorted(set(on_disk) - set(computed_by_id)):
        report.messages.append(
            f"step removed: {step_id} ({on_disk[step_id].text!r}) present only in steps.jsonl"
        )
    for step_id in sorted(set(on_disk) & set(computed_by_id)):
        current, expected = on_disk[step_id], computed_by_id[step_id]
        changed = [
            name
            for name in Step.__dataclass_fields__
            if getattr(current, name) != getattr(expected, name)
        ]
        if changed:
            report.messages.append(f"step changed: {step_id} fields {', '.join(changed)}")

    report.clean = not report.messages
    return report
