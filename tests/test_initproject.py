"""Tests for dolt_bdd.initproject.initialize."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from dolt_bdd.initproject import (
    GITIGNORE_LINE,
    HOOK_MARKER,
    SNIPPET_START,
    InitReport,
    initialize,
)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    return tmp_path


def test_initialize_creates_scaffolding(repo: Path) -> None:
    report = initialize(repo)
    assert isinstance(report, InitReport)

    assert (repo / ".bdd" / "meta").is_dir()
    config = repo / ".bdd" / "config.toml"
    assert config.is_file()
    assert 'features_dir = "features"' in config.read_text()

    assert (repo / "features").is_dir()

    gitignore = repo / ".gitignore"
    assert GITIGNORE_LINE in gitignore.read_text().splitlines()

    hook = repo / ".git" / "hooks" / "pre-commit"
    assert hook.is_file()
    assert HOOK_MARKER in hook.read_text()
    assert os.access(hook, os.X_OK)

    for skill in ("bdd-author", "bdd-groom"):
        skill_md = repo / ".claude" / "skills" / skill / "SKILL.md"
        text = skill_md.read_text()
        assert text.startswith("---")
        assert f"name: {skill}" in text
        assert "description:" in text

    claude_md = (repo / "CLAUDE.md").read_text()
    assert SNIPPET_START in claude_md
    assert "<!-- dolt-bdd:end -->" in claude_md
    assert "bdd find-step" in claude_md

    # Lazy sync either ran or landed in warnings; never raises.
    assert all(isinstance(w, str) for w in report.warnings)


def test_second_run_is_idempotent(repo: Path) -> None:
    initialize(repo)
    before = {
        p: (repo / p).read_text()
        for p in (".gitignore", "CLAUDE.md", ".bdd/config.toml", ".git/hooks/pre-commit")
    }

    report = initialize(repo)

    assert report.skipped  # mostly skipped on the second run
    assert not any("appended" in c for c in report.created)
    for path, content in before.items():
        assert (repo / path).read_text() == content, f"{path} changed on second run"

    # Snippet not duplicated.
    assert (repo / "CLAUDE.md").read_text().count(SNIPPET_START) == 1
    assert (repo / ".gitignore").read_text().count(GITIGNORE_LINE) == 1


def test_existing_precommit_hook_preserved_and_appended(repo: Path) -> None:
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(parents=True, exist_ok=True)
    original = "#!/bin/sh\necho existing-hook\n"
    hook.write_text(original)

    initialize(repo)

    content = hook.read_text()
    assert "echo existing-hook" in content
    assert HOOK_MARKER in content
    assert content.count("#!/bin/sh") == 1  # shebang not duplicated
    assert os.access(hook, os.X_OK)

    # Re-run: not appended twice.
    initialize(repo)
    assert hook.read_text() == content


def test_gitignore_appended_not_clobbered(repo: Path) -> None:
    gitignore = repo / ".gitignore"
    gitignore.write_text("*.pyc\n__pycache__/")  # no trailing newline

    initialize(repo)

    lines = gitignore.read_text().splitlines()
    assert lines[0] == "*.pyc"
    assert "__pycache__/" in lines
    assert GITIGNORE_LINE in lines


def test_existing_claude_md_appended(repo: Path) -> None:
    claude_md = repo / "CLAUDE.md"
    claude_md.write_text("# My project\n\nHouse rules.\n")

    initialize(repo)

    content = claude_md.read_text()
    assert content.startswith("# My project")
    assert SNIPPET_START in content


def test_custom_features_dir(repo: Path) -> None:
    initialize(repo, features_dir="specs/features")
    assert (repo / "specs" / "features").is_dir()


def test_sync_failure_lands_in_warnings(repo: Path, monkeypatch) -> None:
    import builtins

    real_import = builtins.__import__

    def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name in ("sync", "dolt_bdd.sync") or name.endswith(".sync"):
            raise ImportError("sync not available")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    report = initialize(repo)
    assert any("sync" in w for w in report.warnings)
