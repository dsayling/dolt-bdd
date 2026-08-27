from pathlib import Path

from dolt_bdd import ids
from dolt_bdd.features import parse_all_features, parse_feature_file

FEATURE = """\
@billing @wip
Feature: Checkout
  Money changes hands.

  Background:
    Given a clean cart

  Scenario: Simple purchase
    Given a user "bob"
    And a balance of 100
    When the user buys 2 widgets
    Then the order succeeds
    But no email is sent

  @outline
  Scenario Outline: Bulk purchase
    Given a user <name>
    When the user buys <count> widgets
    Then the order succeeds

    Examples:
      | name | count |
      | ann  | 5     |
"""

RULE_FEATURE = """\
Feature: Refunds

  Rule: Within 30 days
    Background:
      Given a completed order

    Scenario: Full refund
      When a refund is requested
      Then the money is returned
"""


def write(tmp_path: Path, rel: str, content: str) -> Path:
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def test_parse_feature_file_basics(tmp_path):
    path = write(tmp_path, "features/checkout.feature", FEATURE)
    feature = parse_feature_file(path, tmp_path)

    assert feature.path == "features/checkout.feature"
    assert feature.name == "Checkout"
    assert feature.description == "Money changes hands."
    assert feature.tags == ["billing", "wip"]
    assert [s.raw_text for s in feature.background_steps] == ["a clean cart"]
    assert len(feature.scenarios) == 2


def test_scenario_steps_and_keyword_inheritance(tmp_path):
    path = write(tmp_path, "features/checkout.feature", FEATURE)
    feature = parse_feature_file(path, tmp_path)
    scenario = feature.scenarios[0]

    assert scenario.kind == "scenario"
    assert scenario.id == ids.scenario_id("features/checkout.feature", "Simple purchase")
    assert [s.keyword for s in scenario.steps] == ["Given", "And", "When", "Then", "But"]
    # And inherits context from Given; But inherits outcome from Then
    assert [s.keyword_class for s in scenario.steps] == [
        "context", "context", "action", "outcome", "outcome",
    ]
    assert [s.position for s in scenario.steps] == [0, 1, 2, 3, 4]
    assert scenario.steps[0].raw_text == 'a user "bob"'
    assert scenario.steps[0].step_id == ids.step_id("a user {string}")


def test_scenario_outline_keeps_placeholders(tmp_path):
    path = write(tmp_path, "features/checkout.feature", FEATURE)
    feature = parse_feature_file(path, tmp_path)
    outline = feature.scenarios[1]

    assert outline.kind == "scenario_outline"
    assert outline.tags == ["outline"]
    assert outline.steps[0].raw_text == "a user <name>"
    assert outline.steps[0].step_id == ids.step_id("a user {param}")
    assert outline.steps[1].raw_text == "the user buys <count> widgets"


def test_rule_scenarios_flattened_with_rule_background(tmp_path):
    path = write(tmp_path, "features/refunds.feature", RULE_FEATURE)
    feature = parse_feature_file(path, tmp_path)

    assert feature.background_steps == []
    assert len(feature.scenarios) == 1
    scenario = feature.scenarios[0]
    assert scenario.name == "Full refund"
    # Rule background is prepended inline to the rule's scenarios
    assert [s.raw_text for s in scenario.steps] == [
        "a completed order",
        "a refund is requested",
        "the money is returned",
    ]
    assert [s.keyword_class for s in scenario.steps] == ["context", "action", "outcome"]


def test_parse_all_features_sorted_and_relative(tmp_path):
    write(tmp_path, "features/b/second.feature", "Feature: B\n  Scenario: S\n    Given x\n")
    write(tmp_path, "features/a.feature", "Feature: A\n  Scenario: S\n    Given x\n")
    features = parse_all_features(tmp_path, "features")

    assert [f.path for f in features] == ["features/a.feature", "features/b/second.feature"]


def test_parse_all_features_missing_dir(tmp_path):
    assert parse_all_features(tmp_path, "features") == []
