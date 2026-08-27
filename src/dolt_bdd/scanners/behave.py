"""Static scanner for behave step implementations.

Discovers @given/@when/@then/@step decorators by parsing source with `ast`
(user code is never imported). behave's step matcher is stateful per file:
the default matcher is "parse"; a top-level `use_step_matcher("re")` call
switches subsequent decorators in that file to regex, and
`use_step_matcher("parse")` / `use_step_matcher("cfparse")` switch back.
Statements are processed in source order to honor mid-file switching.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Iterator

from .base import StepImplementation
from .pytest_bdd import iter_python_files, parse_python_file

_STEP_NAMES = frozenset({"given", "when", "then", "step"})
_MATCHER_KINDS = {"parse": "parse", "cfparse": "parse", "re": "regex"}
_MATCHER_FUNCS = frozenset({"use_step_matcher", "step_matcher"})


class _ModuleImports:
    """Per-module resolution tables for behave names."""

    def __init__(self) -> None:
        self.step_aliases: dict[str, str] = {}  # local name -> given/when/then/step
        self.module_aliases: set[str] = set()  # local names bound to behave
        self.matcher_aliases: set[str] = set()  # local names bound to use_step_matcher

    def add_import(self, node: ast.Import | ast.ImportFrom) -> None:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "behave" or alias.name.startswith("behave."):
                    self.module_aliases.add(alias.asname or alias.name.split(".")[0])
        elif node.module == "behave":
            for alias in node.names:
                local = alias.asname or alias.name
                lowered = alias.name.lower()
                if lowered in _STEP_NAMES:  # behave exports Given/given etc.
                    self.step_aliases[local] = lowered
                elif alias.name in _MATCHER_FUNCS:
                    self.matcher_aliases.add(local)

    def step_name(self, func: ast.expr) -> str | None:
        """Resolve a decorator callee to given/when/then/step, or None."""
        if isinstance(func, ast.Name):
            return self.step_aliases.get(func.id)
        if (
            isinstance(func, ast.Attribute)
            and func.attr.lower() in _STEP_NAMES
            and isinstance(func.value, ast.Name)
            and func.value.id in self.module_aliases
        ):
            return func.attr.lower()
        return None

    def is_matcher_call(self, func: ast.expr) -> bool:
        if isinstance(func, ast.Name):
            return func.id in self.matcher_aliases
        return (
            isinstance(func, ast.Attribute)
            and func.attr in _MATCHER_FUNCS
            and isinstance(func.value, ast.Name)
            and func.value.id in self.module_aliases
        )


class BehaveScanner:
    """Discovers behave step bindings by static analysis."""

    name = "behave"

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
        # Matcher state is per-file and mutated as statements are visited in
        # source order; the current kind applies to decorators that follow.
        state = {"kind": "parse"}
        yield from self._scan_body(tree.body, imports, state, rel_path)

    def _scan_body(
        self,
        body: list[ast.stmt],
        imports: _ModuleImports,
        state: dict[str, str],
        rel_path: str,
    ) -> Iterator[StepImplementation]:
        for stmt in body:
            if isinstance(stmt, (ast.Import, ast.ImportFrom)):
                imports.add_import(stmt)
            elif isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
                self._maybe_switch_matcher(stmt.value, imports, state)
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                yield from self._scan_function(stmt, imports, state, rel_path)
                yield from self._scan_body(stmt.body, imports, state, rel_path)
            elif isinstance(stmt, (ast.ClassDef, ast.If, ast.Try, ast.With, ast.For, ast.While)):
                for inner in ast.iter_child_nodes(stmt):
                    if isinstance(inner, ast.stmt):
                        yield from self._scan_body([inner], imports, state, rel_path)

    def _maybe_switch_matcher(
        self, call: ast.Call, imports: _ModuleImports, state: dict[str, str]
    ) -> None:
        if not imports.is_matcher_call(call.func) or not call.args:
            return
        arg = call.args[0]
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            kind = _MATCHER_KINDS.get(arg.value)
            if kind is not None:
                state["kind"] = kind

    def _scan_function(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef,
        imports: _ModuleImports,
        state: dict[str, str],
        rel_path: str,
    ) -> Iterator[StepImplementation]:
        for decorator in node.decorator_list:
            if not isinstance(decorator, ast.Call) or not decorator.args:
                continue
            step_name = imports.step_name(decorator.func)
            if step_name is None:
                continue
            arg = decorator.args[0]
            if not (isinstance(arg, ast.Constant) and isinstance(arg.value, str)):
                self.skipped_dynamic += 1
                continue
            yield StepImplementation(
                scanner=self.name,
                pattern=arg.value,
                kind=state["kind"],
                path=rel_path,
                line=decorator.lineno,
                step_type=None if step_name == "step" else step_name,
            )
