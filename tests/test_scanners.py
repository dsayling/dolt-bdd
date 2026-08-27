"""Tests for the pytest-bdd and behave step-implementation scanners."""

from __future__ import annotations

from pathlib import Path
from textwrap import dedent

from dolt_bdd.scanners import StepImplementation, implementation_matches
from dolt_bdd.scanners.behave import BehaveScanner
from dolt_bdd.scanners.pytest_bdd import PytestBddScanner


def write(root: Path, rel: str, source: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dedent(source), encoding="utf-8")
    return path


def scan(scanner, root: Path) -> list[StepImplementation]:
    return list(scanner.scan(root))


def by_pattern(impls: list[StepImplementation]) -> dict[str, StepImplementation]:
    return {impl.pattern: impl for impl in impls}


# pytest-bdd ------------------------------------------------------------------


class TestPytestBddScanner:
    def test_literal_and_parsers_forms(self, tmp_path: Path) -> None:
        write(
            tmp_path,
            "tests/steps/test_login.py",
            '''
            from pytest_bdd import given, when, then, parsers

            @given("a logged-in user")
            def user():
                pass

            @when(parsers.parse("I enter {count:d} items"))
            def enter(count):
                pass

            @when(parsers.cfparse("I add {n:Number} widgets"))
            def add(n):
                pass

            @then(parsers.re(r"^the total is (?P<total>\\d+)$"))
            def total(total):
                pass
            ''',
        )
        impls = by_pattern(scan(PytestBddScanner(), tmp_path))
        assert set(impls) == {
            "a logged-in user",
            "I enter {count:d} items",
            "I add {n:Number} widgets",
            r"^the total is (?P<total>\d+)$",
        }
        assert impls["a logged-in user"].kind == "literal"
        assert impls["a logged-in user"].step_type == "given"
        assert impls["I enter {count:d} items"].kind == "parse"
        assert impls["I enter {count:d} items"].step_type == "when"
        assert impls["I add {n:Number} widgets"].kind == "parse"
        assert impls[r"^the total is (?P<total>\d+)$"].kind == "regex"
        assert impls[r"^the total is (?P<total>\d+)$"].step_type == "then"

    def test_aliased_imports(self, tmp_path: Path) -> None:
        write(
            tmp_path,
            "steps.py",
            '''
            from pytest_bdd import given as g, parsers as p
            from pytest_bdd.parsers import parse as P, re as R
            import pytest_bdd as pb

            @g("an aliased given")
            def a():
                pass

            @pb.when(P("I wait {seconds:d} seconds"))
            def b(seconds):
                pass

            @pb.then(R(r"done in (\\d+)ms"))
            def c():
                pass

            @pb.step(p.parse("a generic {thing}"))
            def d(thing):
                pass
            ''',
        )
        impls = by_pattern(scan(PytestBddScanner(), tmp_path))
        assert impls["an aliased given"].kind == "literal"
        assert impls["an aliased given"].step_type == "given"
        assert impls["I wait {seconds:d} seconds"].kind == "parse"
        assert impls["I wait {seconds:d} seconds"].step_type == "when"
        assert impls[r"done in (\d+)ms"].kind == "regex"
        assert impls[r"done in (\d+)ms"].step_type == "then"
        assert impls["a generic {thing}"].kind == "parse"
        assert impls["a generic {thing}"].step_type is None

    def test_step_decorator_has_no_step_type(self, tmp_path: Path) -> None:
        write(
            tmp_path,
            "steps.py",
            '''
            from pytest_bdd import step

            @step("a shared step")
            def shared():
                pass
            ''',
        )
        (impl,) = scan(PytestBddScanner(), tmp_path)
        assert impl.step_type is None
        assert impl.kind == "literal"
        assert impl.scanner == "pytest-bdd"

    def test_fstring_pattern_is_skipped_and_counted(self, tmp_path: Path) -> None:
        write(
            tmp_path,
            "steps.py",
            '''
            from pytest_bdd import given

            NAME = "bob"

            @given(f"a user named {NAME}")
            def a():
                pass

            @given("a resolvable step")
            def b():
                pass
            ''',
        )
        scanner = PytestBddScanner()
        impls = scan(scanner, tmp_path)
        assert [i.pattern for i in impls] == ["a resolvable step"]
        assert scanner.skipped_dynamic == 1

    def test_path_and_line(self, tmp_path: Path) -> None:
        write(
            tmp_path,
            "pkg/sub/steps.py",
            '''
            from pytest_bdd import given

            @given("positioned step")
            def a():
                pass
            ''',
        )
        (impl,) = scan(PytestBddScanner(), tmp_path)
        assert impl.path == "pkg/sub/steps.py"
        assert impl.line == 4  # dedented source: decorator on line 4

    def test_unrelated_decorators_ignored(self, tmp_path: Path) -> None:
        write(
            tmp_path,
            "steps.py",
            '''
            from somewhere import given

            @given("not a pytest-bdd step")
            def a():
                pass
            ''',
        )
        assert scan(PytestBddScanner(), tmp_path) == []


# behave ----------------------------------------------------------------------


class TestBehaveScanner:
    def test_default_matcher_is_parse(self, tmp_path: Path) -> None:
        write(
            tmp_path,
            "features/steps/basic.py",
            '''
            from behave import given, when, then

            @given("a user named {name}")
            def a(context, name):
                pass

            @then("the cart has {count:d} items")
            def b(context, count):
                pass
            ''',
        )
        impls = by_pattern(scan(BehaveScanner(), tmp_path))
        assert impls["a user named {name}"].kind == "parse"
        assert impls["a user named {name}"].step_type == "given"
        assert impls["the cart has {count:d} items"].kind == "parse"
        assert impls["the cart has {count:d} items"].scanner == "behave"

    def test_use_step_matcher_switches_mid_file_and_back(self, tmp_path: Path) -> None:
        write(
            tmp_path,
            "features/steps/switching.py",
            '''
            from behave import given, when, then, use_step_matcher

            @given("a parse step {x}")
            def a(context, x):
                pass

            use_step_matcher("re")

            @when(r"I press (?P<button>\\w+)")
            def b(context, button):
                pass

            use_step_matcher("parse")

            @then("I see {count:d} results")
            def c(context, count):
                pass
            ''',
        )
        impls = by_pattern(scan(BehaveScanner(), tmp_path))
        assert impls["a parse step {x}"].kind == "parse"
        assert impls[r"I press (?P<button>\w+)"].kind == "regex"
        assert impls[r"I press (?P<button>\w+)"].step_type == "when"
        assert impls["I see {count:d} results"].kind == "parse"

    def test_cfparse_matcher_maps_to_parse(self, tmp_path: Path) -> None:
        write(
            tmp_path,
            "steps.py",
            '''
            from behave import step, use_step_matcher

            use_step_matcher("re")
            use_step_matcher("cfparse")

            @step("a cfparse {thing}")
            def a(context, thing):
                pass
            ''',
        )
        (impl,) = scan(BehaveScanner(), tmp_path)
        assert impl.kind == "parse"
        assert impl.step_type is None

    def test_module_qualified_decorators(self, tmp_path: Path) -> None:
        write(
            tmp_path,
            "steps.py",
            '''
            import behave

            @behave.given("a qualified step")
            def a(context):
                pass

            behave.use_step_matcher("re")

            @behave.when(r"regex (\\d+) step")
            def b(context):
                pass
            ''',
        )
        impls = by_pattern(scan(BehaveScanner(), tmp_path))
        assert impls["a qualified step"].kind == "parse"
        assert impls["a qualified step"].step_type == "given"
        assert impls[r"regex (\d+) step"].kind == "regex"
        assert impls[r"regex (\d+) step"].step_type == "when"


# shared behavior -------------------------------------------------------------


class TestDirectorySkipping:
    def test_skipped_dirs_are_ignored(self, tmp_path: Path) -> None:
        hidden = '''
            from pytest_bdd import given
            from behave import when

            @given("should never be found")
            def a():
                pass
            '''
        for rel in (
            ".venv/lib/steps.py",
            "venv/steps.py",
            "node_modules/pkg/steps.py",
            "sub/site-packages/steps.py",
            "__pycache__/steps.py",
            ".hidden/steps.py",
        ):
            write(tmp_path, rel, hidden)
        write(
            tmp_path,
            "real/steps.py",
            '''
            from pytest_bdd import given

            @given("a real step")
            def a():
                pass
            ''',
        )
        impls = scan(PytestBddScanner(), tmp_path)
        assert [i.pattern for i in impls] == ["a real step"]
        assert scan(BehaveScanner(), tmp_path) == []


class TestImplementationMatches:
    def test_literal_end_to_end(self, tmp_path: Path) -> None:
        write(
            tmp_path,
            "steps.py",
            '''
            from pytest_bdd import given

            @given("a logged-in user")
            def a():
                pass
            ''',
        )
        (impl,) = scan(PytestBddScanner(), tmp_path)
        assert implementation_matches(impl, "a logged-in user")
        assert not implementation_matches(impl, "a logged-out user")

    def test_parse_end_to_end(self, tmp_path: Path) -> None:
        write(
            tmp_path,
            "steps.py",
            '''
            from behave import when

            @when("I add {count:d} items to the cart")
            def a(context, count):
                pass
            ''',
        )
        (impl,) = scan(BehaveScanner(), tmp_path)
        assert impl.kind == "parse"
        assert implementation_matches(impl, "I add 3 items to the cart")
        assert not implementation_matches(impl, "I remove 3 items from the cart")

    def test_regex_end_to_end(self, tmp_path: Path) -> None:
        write(
            tmp_path,
            "steps.py",
            '''
            from pytest_bdd import then, parsers

            @then(parsers.re(r"^the total is (?P<total>\\d+)$"))
            def a(total):
                pass
            ''',
        )
        (impl,) = scan(PytestBddScanner(), tmp_path)
        assert impl.kind == "regex"
        assert implementation_matches(impl, "the total is 42")
        assert not implementation_matches(impl, "the total is many")
