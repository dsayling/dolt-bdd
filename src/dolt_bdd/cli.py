"""bdd CLI.

  bdd init        scaffold .bdd/, dolt db, hooks, skills, CLAUDE.md snippet
  bdd sync        parse features + scan impls -> update JSONL + rebuild Dolt
  bdd verify      CI gate: recompute and compare against committed JSONL
  bdd find-step   layered search (exact -> alias -> fuzzy -> semantic) for a step
  bdd lint        near-duplicate + unimplemented-with-near-match report
  bdd glossary    add/find/list domain definitions
  bdd alias       record a retired step phrasing -> canonical survivor
  bdd sql         raw SQL passthrough to the local Dolt index
  bdd stats       registry overview
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import typer

app = typer.Typer(no_args_is_help=True, help="Dolt-backed BDD step & scenario registry.")
glossary_app = typer.Typer(no_args_is_help=True, help="Domain definitions captured during authoring.")
alias_app = typer.Typer(no_args_is_help=True, help="Retired step phrasings mapped to canonical steps.")
app.add_typer(glossary_app, name="glossary")
app.add_typer(alias_app, name="alias")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _root() -> Path:
    from .config import find_repo_root

    root = find_repo_root()
    if root is None:
        typer.secho("Not inside a repo (no .bdd/ or .git/ found). Run `bdd init` first.", fg="red")
        raise typer.Exit(2)
    return root


def _fail(msg: str) -> "typer.Exit":
    typer.secho(msg, fg="red")
    return typer.Exit(1)


@app.command()
def init(
    features_dir: str = typer.Option("features", help="Directory holding .feature files."),
    path: Path = typer.Option(Path("."), help="Repo root to initialize."),
) -> None:
    """Scaffold .bdd/, config, git hook, Claude skills, and the CLAUDE.md snippet."""
    from .initproject import initialize

    report = initialize(path.resolve(), features_dir=features_dir)
    for item in report.created:
        typer.secho(f"  created  {item}", fg="green")
    for item in report.skipped:
        typer.echo(f"  skipped  {item}")
    for item in report.warnings:
        typer.secho(f"  warning  {item}", fg="yellow")
    typer.echo("Initialized. Author features, then run `bdd sync`.")


@app.command()
def sync(
    no_dolt: bool = typer.Option(False, "--no-dolt", help="Update JSONL only; skip the Dolt index."),
) -> None:
    """Reconcile feature files + step implementations into .bdd/meta/ and the Dolt index."""
    from .sync import sync as run_sync

    report = run_sync(_root(), use_dolt=not no_dolt)
    typer.echo(
        f"features={report.features_count} scenarios={report.scenarios_count} "
        f"steps={report.steps_total} (implemented={report.steps_implemented} "
        f"pending={report.steps_pending} new={len(report.steps_new)})"
    )
    for sid in report.steps_new:
        typer.secho(f"  new step {sid}", fg="green")
    if report.unreferenced_step_ids:
        typer.secho(f"  unreferenced steps: {', '.join(report.unreferenced_step_ids)}", fg="yellow")
    for scenario_id, alias_id, canonical_id in report.aliased_usages:
        typer.secho(
            f"  scenario {scenario_id} uses retired phrasing {alias_id} -> use {canonical_id}",
            fg="yellow",
        )
    if report.dolt_updated:
        typer.echo("  dolt index updated")


@app.command()
def verify() -> None:
    """CI gate: fail if .bdd/meta/ is out of sync with feature files and code."""
    from .sync import verify as run_verify

    report = run_verify(_root())
    if report.clean:
        typer.secho("clean: JSONL matches features and step implementations", fg="green")
        return
    for msg in report.messages:
        typer.secho(f"  drift: {msg}", fg="red")
    raise _fail("out of sync — run `bdd sync` and commit the result")


@app.command("find-step")
def find_step(
    text: str = typer.Argument(..., help="Candidate step text (keyword optional)."),
    k: int = typer.Option(10, "--k", "-k", help="Max results."),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output."),
) -> None:
    """Search existing steps before writing a new one: exact -> alias -> fuzzy -> semantic."""
    from .config import load_config
    from .dedup import StepIndex
    from .store import MetaStore

    root = _root()
    meta = MetaStore(root)
    index = StepIndex(meta.load_steps(), meta.load_aliases(), load_config(root), meta=meta)
    matches = index.find(text, k=k)
    if as_json:
        typer.echo(
            json.dumps(
                [
                    {
                        "id": m.step.id,
                        "score": round(m.score, 1),
                        "method": m.method,
                        "status": m.step.status,
                        "text": m.step.text,
                        "impl": m.step.impl,
                    }
                    for m in matches
                ],
                indent=2,
            )
        )
        return
    if not matches:
        typer.echo("no matches — safe to create a new step (it will start as `pending`)")
        return
    for m in matches:
        impl = ""
        if m.step.impl:
            impl = f"  [{m.step.impl.get('path')}:{m.step.impl.get('line')}]"
        typer.echo(
            f"{m.score:5.1f}  {m.method:<8} {m.step.status:<11} {m.step.id}  {m.step.text}{impl}"
        )


@app.command()
def lint(
    strict: bool = typer.Option(False, help="Exit non-zero when findings exist (CI)."),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output."),
) -> None:
    """Report near-duplicate steps, pending steps with an implemented near-match, and unreferenced steps."""
    from .config import load_config
    from .dedup import find_duplicates
    from .features import parse_all_features
    from .store import MetaStore

    root = _root()
    config = load_config(root)
    meta = MetaStore(root)
    steps = meta.load_steps()

    pairs = find_duplicates(steps, config, meta=meta)
    reusable = [
        p for p in pairs
        if {"implemented", "pending"} == {p.a.status, p.b.status}
    ]

    used_ids: set[str] = set()
    for feature in parse_all_features(root, config.features_dir):
        for step in feature.background_steps:
            used_ids.add(step.step_id)
        for scenario in feature.scenarios:
            for step in scenario.steps:
                used_ids.add(step.step_id)
    unreferenced = sorted(
        sid for sid, s in steps.items()
        if sid not in used_ids and s.status != "deprecated"
    )

    if as_json:
        typer.echo(
            json.dumps(
                {
                    "duplicates": [
                        {"a": p.a.id, "a_text": p.a.text, "b": p.b.id, "b_text": p.b.text,
                         "score": round(p.score, 1), "method": p.method}
                        for p in pairs
                    ],
                    "pending_with_implemented_match": [
                        {"a": p.a.id, "b": p.b.id, "score": round(p.score, 1)} for p in reusable
                    ],
                    "unreferenced": unreferenced,
                },
                indent=2,
            )
        )
    else:
        if pairs:
            typer.secho(f"{len(pairs)} near-duplicate pair(s):", fg="yellow")
            for p in pairs:
                typer.echo(f"  {p.score:5.1f} {p.method:<8} {p.a.id} \"{p.a.text}\"")
                typer.echo(f"                  ~ {p.b.id} \"{p.b.text}\"")
        if reusable:
            typer.secho(
                f"{len(reusable)} pending step(s) have an implemented near-match — reuse or alias them:",
                fg="yellow",
            )
            for p in reusable:
                pending, done = (p.a, p.b) if p.a.status == "pending" else (p.b, p.a)
                typer.echo(f"  pending {pending.id} \"{pending.text}\" ~ implemented {done.id} \"{done.text}\"")
        if unreferenced:
            typer.secho(f"{len(unreferenced)} step(s) referenced by no scenario:", fg="yellow")
            for sid in unreferenced:
                typer.echo(f"  {sid} \"{steps[sid].text}\"")
        if not (pairs or reusable or unreferenced):
            typer.secho("no findings", fg="green")
    if strict and (pairs or reusable or unreferenced):
        raise typer.Exit(1)


@glossary_app.command("add")
def glossary_add(
    term: str = typer.Option(..., help="The domain term."),
    definition: str = typer.Option(..., help="What it means, as the user defined it."),
    example: list[str] = typer.Option([], help="Example usage (repeatable)."),
    related: list[str] = typer.Option([], help="Related term (repeatable)."),
    source: str = typer.Option("", help="Where this definition came from (session, PR, person)."),
) -> None:
    """Capture a domain definition so it survives the session that produced it."""
    from .ids import glossary_id
    from .models import GlossaryTerm
    from .store import MetaStore

    meta = MetaStore(_root())
    terms = meta.load_glossary()
    gid = glossary_id(term)
    existing = terms.get(gid)
    now = _now()
    if existing:
        existing.definition = definition
        existing.examples = sorted(set(existing.examples) | set(example))
        existing.related = sorted(set(existing.related) | set(related))
        existing.source = source or existing.source
        existing.updated_at = now
        typer.echo(f"updated {gid} \"{term}\"")
    else:
        terms[gid] = GlossaryTerm(
            id=gid, term=term, definition=definition, examples=list(example),
            related=list(related), source=source, created_at=now, updated_at=now,
        )
        typer.secho(f"added {gid} \"{term}\"", fg="green")
    meta.save_glossary(terms.values())
    _refresh_dolt_quietly()


@glossary_app.command("find")
def glossary_find(query: str = typer.Argument(...)) -> None:
    """Fuzzy-search glossary terms and definitions."""
    from rapidfuzz import fuzz

    from .store import MetaStore

    terms = MetaStore(_root()).load_glossary()
    scored = []
    q = query.lower()
    for t in terms.values():
        score = max(
            fuzz.partial_ratio(q, t.term.lower()),
            fuzz.token_set_ratio(q, t.term.lower()),
            fuzz.partial_ratio(q, t.definition.lower()) * 0.9,
        )
        if score >= 60:
            scored.append((score, t))
    if not scored:
        typer.echo("no glossary matches")
        return
    for score, t in sorted(scored, key=lambda x: -x[0]):
        typer.echo(f"{score:5.1f}  {t.term}: {t.definition}")
        for ex in t.examples:
            typer.echo(f"         e.g. {ex}")


@glossary_app.command("list")
def glossary_list() -> None:
    """List every captured domain definition."""
    from .store import MetaStore

    terms = MetaStore(_root()).load_glossary()
    if not terms:
        typer.echo("glossary is empty")
        return
    for t in sorted(terms.values(), key=lambda t: t.term.lower()):
        typer.echo(f"{t.term}: {t.definition}")


@alias_app.command("add")
def alias_add(
    alias_text: str = typer.Argument(..., help="The retired/duplicate phrasing."),
    to: str = typer.Option(..., help="Canonical step: an st-... id or the step text."),
    reason: str = typer.Option("", help="Why this phrasing was consolidated."),
    retire: bool = typer.Option(
        False, help="If the alias phrasing still exists as a step, mark it deprecated."
    ),
) -> None:
    """Record that a phrasing was consolidated into a canonical step, so agents get redirected."""
    from .ids import step_id
    from .models import StepAlias
    from .normalize import normalize_step
    from .store import MetaStore

    meta = MetaStore(_root())
    steps = meta.load_steps()

    canonical_id = to if to.startswith("st-") else step_id(normalize_step(to).text)
    if canonical_id not in steps:
        raise _fail(f"canonical step {canonical_id} not found — run `bdd find-step` to locate it")

    aid = step_id(normalize_step(alias_text).text)
    if aid == canonical_id:
        raise _fail("alias normalizes to the canonical step itself; nothing to record")
    if aid in steps and steps[aid].status != "deprecated":
        if not retire:
            raise _fail(
                f"{aid} is still an active step; rewrite its usages first, or pass --retire "
                "to mark it deprecated"
            )
        steps[aid].status = "deprecated"
        meta.save_steps(steps.values())
        typer.secho(f"deprecated {aid}", fg="yellow")

    aliases = meta.load_aliases()
    aliases[aid] = StepAlias(
        id=aid,
        alias_text=normalize_step(alias_text).text,
        canonical_id=canonical_id,
        reason=reason,
        created_at=_now(),
    )
    meta.save_aliases(aliases.values())
    typer.secho(f"alias {aid} -> {canonical_id}", fg="green")
    _refresh_dolt_quietly()


@app.command()
def sql(
    query: str = typer.Argument(..., help="SQL to run against the local Dolt index."),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output."),
) -> None:
    """Query the Dolt index (tables: features, scenarios, scenario_steps, steps, step_aliases, glossary)."""
    from .dolt import DoltDB
    from .store import BDD_DIR

    db = DoltDB(_root() / BDD_DIR / "dolt")
    if not db.exists:
        raise _fail("no Dolt index yet — run `bdd sync` first")
    rows = db.query(query)
    if as_json:
        typer.echo(json.dumps(rows, indent=2, default=str))
        return
    if not rows:
        typer.echo("(no rows)")
        return
    cols = list(rows[0].keys())
    widths = {c: max(len(c), *(len(str(r.get(c, ""))) for r in rows)) for c in cols}
    typer.echo("  ".join(c.ljust(widths[c]) for c in cols))
    for r in rows:
        typer.echo("  ".join(str(r.get(c, "")).ljust(widths[c]) for c in cols))


@app.command()
def stats() -> None:
    """Registry overview: features, scenarios, steps by status, glossary, aliases."""
    from .config import load_config
    from .features import parse_all_features
    from .store import MetaStore

    root = _root()
    meta = MetaStore(root)
    steps = meta.load_steps()
    features = parse_all_features(root, load_config(root).features_dir)
    by_status: dict[str, int] = {}
    for s in steps.values():
        by_status[s.status] = by_status.get(s.status, 0) + 1
    typer.echo(f"features:  {len(features)}")
    typer.echo(f"scenarios: {sum(len(f.scenarios) for f in features)}")
    typer.echo(
        f"steps:     {len(steps)} ("
        + ", ".join(f"{k}={v}" for k, v in sorted(by_status.items()))
        + ")"
    )
    typer.echo(f"aliases:   {len(meta.load_aliases())}")
    typer.echo(f"glossary:  {len(meta.load_glossary())}")


def _refresh_dolt_quietly() -> None:
    """Keep the Dolt index fresh after a JSONL mutation; never fail the mutation over it."""
    from .store import BDD_DIR

    root = _root()
    if not (root / BDD_DIR / "dolt" / ".dolt").exists():
        return
    try:
        from .sync import sync as run_sync

        run_sync(root, use_dolt=True)
    except Exception as exc:  # index refresh is best-effort; JSONL already saved
        typer.secho(f"warning: dolt index refresh failed: {exc}", fg="yellow")


if __name__ == "__main__":
    app()
