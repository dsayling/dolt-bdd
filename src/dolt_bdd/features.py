"""Parse .feature files into models via the official Cucumber Gherkin parser.

Rule handling: scenarios under a Rule are flattened into the feature's scenario
list. A Rule's Background steps are prepended *inline* to each of that rule's
scenarios (positions renumbered), rather than merged into the feature-level
background — this keeps feature.background_steps meaning exactly "the
feature-level Background" while still preserving rule semantics per scenario.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from gherkin.parser import Parser

from . import ids
from .models import Feature, Scenario, ScenarioStep
from .normalize import keyword_class, normalize_step, strip_keyword


def _tags(node: dict[str, Any]) -> list[str]:
    return [t["name"].lstrip("@") for t in node.get("tags", [])]


def _build_steps(raw_steps: list[dict[str, Any]]) -> list[ScenarioStep]:
    steps: list[ScenarioStep] = []
    previous_class: str | None = None
    for position, raw in enumerate(raw_steps):
        keyword = raw["keyword"].strip()
        klass = keyword_class(keyword, previous_class)
        previous_class = klass
        raw_text = strip_keyword(f"{keyword} {raw['text']}")
        normalized = normalize_step(raw_text)
        steps.append(
            ScenarioStep(
                position=position,
                keyword=keyword,
                keyword_class=klass,
                raw_text=raw_text,
                step_id=ids.step_id(normalized.text),
            )
        )
    return steps


def _build_scenario(
    node: dict[str, Any],
    feature_path: str,
    inherited_tags: list[str],
    prefix_steps: list[dict[str, Any]],
) -> Scenario:
    kind = "scenario_outline" if node.get("examples") else "scenario"
    steps = _build_steps([*prefix_steps, *node["steps"]])
    return Scenario(
        id=ids.scenario_id(feature_path, node["name"]),
        feature_path=feature_path,
        name=node["name"],
        kind=kind,
        tags=[*inherited_tags, *_tags(node)],
        steps=steps,
    )


def parse_feature_file(path: Path, repo_root: Path) -> Feature:
    rel_path = path.resolve().relative_to(repo_root.resolve()).as_posix()
    document = Parser().parse(path.read_text(encoding="utf-8"))
    node = document["feature"]
    feature = Feature(
        path=rel_path,
        name=node["name"],
        description=node.get("description", "").strip(),
        tags=_tags(node),
    )
    for child in node["children"]:
        if "background" in child:
            feature.background_steps = _build_steps(child["background"]["steps"])
        elif "scenario" in child:
            feature.scenarios.append(_build_scenario(child["scenario"], rel_path, [], []))
        elif "rule" in child:
            rule = child["rule"]
            rule_tags = _tags(rule)
            rule_background: list[dict[str, Any]] = []
            for rule_child in rule["children"]:
                if "background" in rule_child:
                    rule_background = rule_child["background"]["steps"]
                elif "scenario" in rule_child:
                    feature.scenarios.append(
                        _build_scenario(rule_child["scenario"], rel_path, rule_tags, rule_background)
                    )
    return feature


def parse_all_features(repo_root: Path, features_dir: str) -> list[Feature]:
    root = repo_root / features_dir
    if not root.is_dir():
        return []
    return [
        parse_feature_file(path, repo_root)
        for path in sorted(root.glob("**/*.feature"))
    ]
