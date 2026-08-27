"""Thin subprocess wrapper over the `dolt` CLI (no sql-server).

Empirical notes on `dolt sql -r json` (dolt 2.1.x):
- results come back as {"rows": [...]}; an empty result set is just {}
- NULL columns are omitted from row objects entirely
- JSON-typed columns come back as parsed JSON values, not strings
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any


class DoltError(RuntimeError):
    pass


def sql_quote(value: Any) -> str:
    """Render a Python value as a SQL literal (single-quote escaping)."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return str(value)
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return "'" + text.replace("\\", "\\\\").replace("'", "''") + "'"


SCHEMA_STATEMENTS = (
    # TEXT columns cannot be primary keys in dolt (key length required),
    # so key columns are varchar(255); ids/paths are short by construction.
    """CREATE TABLE IF NOT EXISTS features (
        path varchar(255) PRIMARY KEY,
        name text, description text, tags json
    )""",
    """CREATE TABLE IF NOT EXISTS scenarios (
        id varchar(255) PRIMARY KEY,
        feature_path text, name text, kind text, tags json
    )""",
    """CREATE TABLE IF NOT EXISTS scenario_steps (
        scenario_id varchar(255), position int,
        keyword text, keyword_class text, raw_text text, step_id text,
        PRIMARY KEY (scenario_id, position)
    )""",
    """CREATE TABLE IF NOT EXISTS steps (
        id varchar(255) PRIMARY KEY,
        text text, normalized text, keyword_class text, status text,
        slots json, impl json, tags json, notes text, created_at text
    )""",
    """CREATE TABLE IF NOT EXISTS step_aliases (
        id varchar(255) PRIMARY KEY,
        alias_text text, canonical_id text, reason text, created_at text
    )""",
    """CREATE TABLE IF NOT EXISTS glossary (
        id varchar(255) PRIMARY KEY,
        term text, definition text, examples json, related json,
        source text, created_at text, updated_at text
    )""",
)


class DoltDB:
    def __init__(self, dolt_dir: Path):
        self.dolt_dir = Path(dolt_dir)

    @property
    def exists(self) -> bool:
        return (self.dolt_dir / ".dolt").is_dir()

    def _run(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        proc = subprocess.run(
            ["dolt", *args],
            cwd=self.dolt_dir,
            capture_output=True,
            text=True,
        )
        if check and proc.returncode != 0:
            raise DoltError(
                f"dolt {' '.join(args[:2])} failed: {proc.stderr.strip() or proc.stdout.strip()}"
            )
        return proc

    def initialize(self) -> None:
        self.dolt_dir.mkdir(parents=True, exist_ok=True)
        if not self.exists:
            self._run("init", "--name", "dolt-bdd", "--email", "bdd@localhost")
        for statement in SCHEMA_STATEMENTS:
            self.execute(statement)

    def execute(self, sql: str) -> None:
        self._run("sql", "-q", sql)

    def query(self, sql: str) -> list[dict[str, Any]]:
        proc = self._run("sql", "-q", sql, "-r", "json")
        payload = json.loads(proc.stdout or "{}")
        return payload.get("rows", [])

    def commit(self, message: str) -> None:
        self._run("add", "-A")
        proc = self._run("commit", "-m", message, check=False)
        if proc.returncode != 0:
            combined = proc.stdout + proc.stderr
            if "nothing to commit" in combined or "no changes added to commit" in combined:
                return
            raise DoltError(f"dolt commit failed: {combined.strip()}")
