"""Static scanner for pytest-bdd step implementations.

Discovers @given/@when/@then/@step decorators by parsing source with `ast`
(user code is never imported). Import aliases are tracked per module so that
`from pytest_bdd import given as g`, `import pytest_bdd as pb`, and
`from pytest_bdd.parsers import parse as P` all resolve correctly.
"""

from __future__ import annotations

import ast
import os
from pathlib import Path
from typing import Iterator

from .base import StepImplementation

SKIP_DIRS = frozenset(
    {".venv", "venv", ".git", ".bdd", "node_modules", "site-packages", "__pycache__"}
)

_STEP_NAMES = frozenset({"given", "when", "then", "step"})
# parsers callable -> StepImplementation.kind
_PARSER_KINDS = {"parse": "parse", "cfparse": "parse", "re": "regex"}


def iter_python_files(repo_root: Path) -> Iterator[Path]:
    """Yield every .py file under repo_root, skipping vendored/hidden dirs."""
    for dirpath, dirnames, filenames in os.walk(repo_root):
        dirnames[:] = sorted(
            d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")
        )
        for filename in sorted(filenames):
            if filename.endswith(".py"):
                yield Path(dirpath) / filename


def parse_python_file(path: Path) -> ast.Module | None:
    """Parse a file into an AST, returning None on unreadable/invalid source."""
    try:
        source = path.read_text(encoding="utf-8")
        return ast.parse(source, filename=str(path))
    except (OSError, SyntaxError, UnicodeDecodeError, ValueError):
        return None


class _ModuleImports:
    """Per-module resolution tables for pytest_bdd names."""

    def __init__(self) -> None:
        self.step_aliases: dict[str, str] = {}  # local name -> given/when/then/step
        self.module_aliases: set[str] = set()  # local names bound to pytest_bdd
        self.parsers_aliases: set[str] = set()  # local names bound to pytest_bdd.parsers
        self.parser_func_aliases: dict[str, str] = {}  # local name -> parse/cfparse/re

    def collect(self, tree: ast.Module) -> None:
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    local = alias.asname or alias.name.split(".")[0]
                    if alias.name == "pytest_bdd":
                        self.module_aliases.add(local)
                    elif alias.name == "pytest_bdd.parsers":
                        if alias.asname:
                            self.parsers_aliases.add(alias.asname)
                        else:  # `import pytest_bdd.parsers` binds `pytest_bdd`
                            self.module_aliases.add(local)
            elif isinstance(node, ast.ImportFrom):
                if node.module == "pytest_bdd":
                    for alias in node.names:
                        local = alias.asname or alias.name
                        if alias.name in _STEP_NAMES:
                            self.step_aliases[local] = alias.name
                        elif alias.name == "parsers":
                            self.parsers_aliases.add(local)
                elif node.module == "pytest_bdd.parsers":
                    for alias in node.names:
                        if alias.name in _PARSER_KINDS:
                            self.parser_func_aliases[alias.asname or alias.name] = alias.name

    def step_name(self, func: ast.expr) -> str | None:
        """Resolve a decorator callee to given/when/then/step, or None."""
        if isinstance(func, ast.Name):
            return self.step_aliases.get(func.id)
        if (
            isinstance(func, ast.Attribute)
            and func.attr in _STEP_NAMES
            and isinstance(func.value, ast.Name)
            and func.value.id in self.module_aliases
        ):
            return func.attr
        return None

    def parser_name(self, func: ast.expr) -> str | None:
        """Resolve a call callee to parse/cfparse/re, or None."""
        if isinstance(func, ast.Name):
            return self.parser_func_aliases.get(func.id)
        if isinstance(func, ast.Attribute) and func.attr in _PARSER_KINDS:
            value = func.value
            # parsers.parse(...) via a `parsers` alias
            if isinstance(value, ast.Name) and value.id in self.parsers_aliases:
                return func.attr
            # pytest_bdd.parsers.parse(...) via a module alias
            if (
                isinstance(value, ast.Attribute)
                and value.attr == "parsers"
                and isinstance(value.value, ast.Name)
                and value.value.id in self.module_aliases
            ):
                return func.attr
        return None


class PytestBddScanner:
    """Discovers pytest-bdd step bindings by static analysis."""

    name = "pytest-bdd"

    def __init__(self) -> None:
        self.skipped_dynamic = 0  # decorators whose pattern isn't statically resolvable

    def scan(self, repo_root: Path) -> Iterator[StepImplementation]:
        repo_root = Path(repo_root)
        for path in iter_python_files(repo_root):
            tree = parse_python_file(path)
            if tree is None:
                continue
            yield from self._scan_module(tree, path.relative_to(repo_root).as_posix())

    def _scan_module(self, tree: ast.Module, rel_path: str) -> Iterator[StepImplementation]:
        imports = _ModuleImports()
        imports.collect(tree)
        if not (imports.step_aliases or imports.module_aliases):
            return
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in node.decorator_list:
                if not isinstance(decorator, ast.Call) or not decorator.args:
                    continue
                step_name = imports.step_name(decorator.func)
                if step_name is None:
                    continue
                resolved = self._resolve_pattern(decorator.args[0], imports)
                if resolved is None:
                    self.skipped_dynamic += 1
                    continue
                pattern, kind = resolved
                yield StepImplementation(
                    scanner=self.name,
                    pattern=pattern,
                    kind=kind,
                    path=rel_path,
                    line=decorator.lineno,
                    step_type=None if step_name == "step" else step_name,
                )

    def _resolve_pattern(
        self, arg: ast.expr, imports: _ModuleImports
    ) -> tuple[str, str] | None:
        """Resolve a decorator's first argument to (pattern, kind), or None."""
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            return arg.value, "literal"
        if isinstance(arg, ast.Call) and arg.args:
            parser = imports.parser_name(arg.func)
            inner = arg.args[0]
            if parser is not None and isinstance(inner, ast.Constant) and isinstance(inner.value, str):
                return inner.value, _PARSER_KINDS[parser]
        return None
