import shutil
from pathlib import Path
from typing import Iterator

import pytest

from dolt_bdd import ids
from dolt_bdd.dolt import DoltDB
from dolt_bdd.models import Step
from dolt_bdd.scanners.base import StepImplementation
from dolt_bdd.store import MetaStore
from dolt_bdd.sync import sync, verify

FEATURE = """\
Feature: Login

  Background:
    Given a running server

  Scenario: Happy path
    Given a user "bob"
    When the user logs in
    Then the dashboard is shown
    And a welcome banner appears

  Scenario Outline: Bad password
    Given a user <name>
    When the user logs in
    Then an error is shown

    Examples:
      | name |
      | eve  |
"""


class FakeScanner:
    def __init__(self, impls: list[StepImplementation]):
        self.name = "fake"
        self._impls = impls

    def scan(self, repo_root: Path) -> Iterator[StepImplementation]:
        yield from self._impls


def make_repo(tmp_path: Path) -> Path:
    (tmp_path / "features").mkdir()
    (tmp_path / "features" / "login.feature").write_text(FEATURE, encoding="utf-8")
    (tmp_path / ".bdd").mkdir()
    return tmp_path


def test_sync_creates_pending_steps(tmp_path):
    repo = make_repo(tmp_path)
    report = sync(repo, use_dolt=False, scanners=[])

    assert report.features_count == 1
    assert report.scenarios_count == 2
    # distinct: server, user "bob", logs in, dashboard, banner, user <name>, error
    assert report.steps_total == 7
    assert len(report.steps_new) == 7
    assert report.steps_pending == 7
    assert report.steps_implemented == 0
    assert not report.dolt_updated

    steps = MetaStore(repo).load_steps()
    user_step = steps[ids.step_id("a user {string}")]
    assert user_step.status == "pending"
    assert user_step.text == 'a user "bob"'
    assert user_step.keyword_class == "context"
    assert user_step.created_at
    assert user_step.slots == [{"index": 0, "type": "string"}]


def test_sync_binds_implementations_and_unbinds(tmp_path):
    repo = make_repo(tmp_path)
    scanner = FakeScanner([
        StepImplementation(
            scanner="fake", pattern='a user "{username}"', kind="parse",
            path="steps/auth.py", line=10,
        ),
        StepImplementation(
            scanner="fake", pattern="the user logs in", kind="literal",
            path="steps/auth.py", line=20,
        ),
    ])
    report = sync(repo, use_dolt=False, scanners=[scanner])
    # 'a user "bob"', 'a user <name>' ({param} matches any slot type), and the literal
    assert report.steps_implemented == 3
    assert report.steps_pending == 4

    steps = MetaStore(repo).load_steps()
    bound = steps[ids.step_id("a user {string}")]
    assert bound.status == "implemented"
    assert bound.impl == {
        "scanner": "fake", "pattern": 'a user "{username}"', "kind": "parse",
        "path": "steps/auth.py", "line": 10,
    }

    # implementations disappear -> implemented falls back to pending
    report = sync(repo, use_dolt=False, scanners=[])
    assert report.steps_implemented == 0
    steps = MetaStore(repo).load_steps()
    assert steps[ids.step_id("a user {string}")].status == "pending"
    assert steps[ids.step_id("a user {string}")].impl is None


def test_sync_leaves_deprecated_alone(tmp_path):
    repo = make_repo(tmp_path)
    sync(repo, use_dolt=False, scanners=[])
    store = MetaStore(repo)
    steps = store.load_steps()
    step_id = ids.step_id("the user logs in")
    steps[step_id].status = "deprecated"
    store.save_steps(steps.values())

    sync(repo, use_dolt=False, scanners=[])
    assert MetaStore(repo).load_steps()[step_id].status == "deprecated"


def test_sync_keeps_and_reports_unreferenced_steps(tmp_path):
    repo = make_repo(tmp_path)
    store = MetaStore(repo)
    orphan = Step(
        id=ids.step_id("an old step"), text="an old step",
        normalized="an old step", keyword_class="context", created_at="2024-01-01T00:00:00+00:00",
    )
    store.save_steps([orphan])

    report = sync(repo, use_dolt=False, scanners=[])
    assert report.unreferenced_step_ids == [orphan.id]
    assert orphan.id in MetaStore(repo).load_steps()


def test_sync_reports_aliased_usages(tmp_path):
    from dolt_bdd.models import StepAlias

    repo = make_repo(tmp_path)
    alias_id = ids.step_id("the user logs in")
    canonical = ids.step_id("the user signs in")
    MetaStore(repo).save_aliases([
        StepAlias(id=alias_id, alias_text="the user logs in", canonical_id=canonical),
    ])

    report = sync(repo, use_dolt=False, scanners=[])
    scenario_ids = {u[0] for u in report.aliased_usages}
    assert all(u[1] == alias_id and u[2] == canonical for u in report.aliased_usages)
    # both scenarios use the aliased step
    assert scenario_ids == {
        ids.scenario_id("features/login.feature", "Happy path"),
        ids.scenario_id("features/login.feature", "Bad password"),
    }


@pytest.mark.skipif(shutil.which("dolt") is None, reason="dolt CLI not installed")
def test_sync_populates_dolt(tmp_path):
    repo = make_repo(tmp_path)
    report = sync(repo, scanners=[])
    assert report.dolt_updated

    db = DoltDB(repo / ".bdd" / "dolt")
    assert db.query("SELECT count(*) AS n FROM features")[0]["n"] == 1
    assert db.query("SELECT count(*) AS n FROM scenarios")[0]["n"] == 2
    assert db.query("SELECT count(*) AS n FROM steps")[0]["n"] == 7
    step_rows = db.query("SELECT count(*) AS n FROM scenario_steps")[0]["n"]
    assert step_rows == 7  # 4 + 3 scenario step lines (backgrounds not per-scenario)
    log = db.query("SELECT message FROM dolt_log")
    assert any(row["message"] == "bdd sync" for row in log)

    # second sync with no changes still succeeds (empty dolt commit tolerated)
    sync(repo, scanners=[])


def test_verify_clean_then_dirty(tmp_path):
    repo = make_repo(tmp_path)
    sync(repo, use_dolt=False, scanners=[])

    report = verify(repo, scanners=[])
    assert report.clean
    assert report.messages == []

    feature = repo / "features" / "login.feature"
    feature.write_text(
        feature.read_text(encoding="utf-8") + "\n  Scenario: Extra\n    Given a brand new step\n",
        encoding="utf-8",
    )
    report = verify(repo, scanners=[])
    assert not report.clean
    assert any("step added" in m for m in report.messages)
    # verify never writes
    assert ids.step_id("a brand new step") not in MetaStore(repo).load_steps()


def test_verify_detects_status_drift(tmp_path):
    repo = make_repo(tmp_path)
    sync(repo, use_dolt=False, scanners=[])
    store = MetaStore(repo)
    steps = store.load_steps()
    step_id = ids.step_id("the user logs in")
    steps[step_id].status = "implemented"
    store.save_steps(steps.values())

    report = verify(repo, scanners=[])
    assert not report.clean
    assert any("step changed" in m and step_id in m for m in report.messages)
