"""Project scaffolding for `bdd init`.

Creates .bdd/ (config + meta), the features dir, the git pre-commit hook, the
Claude Code skills, and the CLAUDE.md agent-rules snippet in a host repo.
Idempotent: a second run reports most work as skipped.
"""

from __future__ import annotations

import stat
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

from .store import BDD_DIR, META_DIR

GITIGNORE_LINE = ".bdd/dolt/"
HOOK_MARKER = "dolt-bdd pre-commit hook"
SNIPPET_START = "<!-- dolt-bdd:start -->"
SKILLS = ("bdd-author", "bdd-groom")


@dataclass
class InitReport:
    created: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _template(*parts: str) -> str:
    """Read a template file shipped as package data."""
    node = resources.files("dolt_bdd").joinpath("templates")
    for part in parts:
        node = node.joinpath(part)
    return node.read_text(encoding="utf-8")


def _ensure_dir(path: Path, label: str, report: InitReport) -> None:
    if path.is_dir():
        report.skipped.append(label)
    else:
        path.mkdir(parents=True, exist_ok=True)
        report.created.append(label)


def _install_hook(repo_root: Path, report: InitReport) -> None:
    hooks_dir = repo_root / ".git" / "hooks"
    if not (repo_root / ".git").exists():
        report.warnings.append(".git not found; pre-commit hook not installed")
        return
    hooks_dir.mkdir(parents=True, exist_ok=True)
    hook_path = hooks_dir / "pre-commit"
    hook_body = _template("hooks", "pre-commit")

    if not hook_path.exists():
        hook_path.write_text(hook_body, encoding="utf-8")
        report.created.append(".git/hooks/pre-commit")
    elif HOOK_MARKER in hook_path.read_text(encoding="utf-8"):
        report.skipped.append(".git/hooks/pre-commit")
    else:
        # Existing foreign hook: append our invocation guarded by a marker.
        lines = hook_body.splitlines()
        body = "\n".join(line for line in lines if not line.startswith("#!"))
        existing = hook_path.read_text(encoding="utf-8")
        appended = (
            existing.rstrip("\n")
            + f"\n\n# --- {HOOK_MARKER} (begin) ---\n"
            + body.strip("\n")
            + f"\n# --- {HOOK_MARKER} (end) ---\n"
        )
        hook_path.write_text(appended, encoding="utf-8")
        report.created.append(".git/hooks/pre-commit (appended)")

    mode = hook_path.stat().st_mode
    hook_path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _ensure_gitignore(repo_root: Path, report: InitReport) -> None:
    gitignore = repo_root / ".gitignore"
    if gitignore.exists():
        content = gitignore.read_text(encoding="utf-8")
        if GITIGNORE_LINE in content.splitlines():
            report.skipped.append(".gitignore")
            return
        if content and not content.endswith("\n"):
            content += "\n"
        content += f"{GITIGNORE_LINE}\n"
        gitignore.write_text(content, encoding="utf-8")
        report.created.append(".gitignore (appended)")
    else:
        gitignore.write_text(f"{GITIGNORE_LINE}\n", encoding="utf-8")
        report.created.append(".gitignore")


def _install_skills(repo_root: Path, report: InitReport) -> None:
    for skill in SKILLS:
        dest = repo_root / ".claude" / "skills" / skill / "SKILL.md"
        label = f".claude/skills/{skill}/SKILL.md"
        if dest.exists():
            report.skipped.append(label)
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(_template("skills", skill, "SKILL.md"), encoding="utf-8")
        report.created.append(label)


def _install_claude_snippet(repo_root: Path, report: InitReport) -> None:
    claude_md = repo_root / "CLAUDE.md"
    snippet = _template("CLAUDE.snippet.md")
    if claude_md.exists():
        content = claude_md.read_text(encoding="utf-8")
        if SNIPPET_START in content:
            report.skipped.append("CLAUDE.md")
            return
        if content and not content.endswith("\n"):
            content += "\n"
        claude_md.write_text(content + "\n" + snippet, encoding="utf-8")
        report.created.append("CLAUDE.md (appended)")
    else:
        claude_md.write_text(snippet, encoding="utf-8")
        report.created.append("CLAUDE.md")


def initialize(repo_root: Path, features_dir: str = "features") -> InitReport:
    """Scaffold dolt-bdd into `repo_root`. Safe to run repeatedly."""
    repo_root = Path(repo_root).resolve()
    report = InitReport()

    bdd_dir = repo_root / BDD_DIR
    _ensure_dir(bdd_dir, f"{BDD_DIR}/", report)
    _ensure_dir(bdd_dir / META_DIR, f"{BDD_DIR}/{META_DIR}/", report)

    config_path = bdd_dir / "config.toml"
    if config_path.exists():
        report.skipped.append(f"{BDD_DIR}/config.toml")
    else:
        config_path.write_text(_template("config.toml"), encoding="utf-8")
        report.created.append(f"{BDD_DIR}/config.toml")

    _ensure_gitignore(repo_root, report)
    _ensure_dir(repo_root / features_dir, f"{features_dir}/", report)
    _install_hook(repo_root, report)
    _install_skills(repo_root, report)
    _install_claude_snippet(repo_root, report)

    # Initial sync (engine module may not be available yet).
    try:
        from .sync import sync

        sync(repo_root)
    except ImportError:
        report.warnings.append("sync engine not available; run `bdd sync` once it is")
    except Exception as exc:  # pragma: no cover - depends on sync internals
        report.warnings.append(f"initial sync failed: {exc}")

    return report
