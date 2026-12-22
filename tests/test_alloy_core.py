import json
import os
from pathlib import Path

import pytest

from alloy import capabilities, planner, recipes, store, trial
from alloy.catalog import search_entries
from alloy.yamlutil import safe_load


def catalog_entries():
    return [
        {
            "name": "alpha-tools",
            "title": "Alpha Tools",
            "description": "Inspect repositories and prepare release evidence",
            "repo": "https://github.com/example/alpha",
            "sha": "a" * 40,
            "tier": "community",
            "category": "tools",
            "version": "1.0.0",
            "subdir": "",
            "platforms": ["linux", "macos"],
            "capabilities": {
                "provides_tools": ["alpha_scan", "alpha_report"],
                "provides_hooks": ["pre_tool_call"],
                "requires_env": ["ALPHA_TOKEN"],
            },
        },
        {
            "name": "beta-memory",
            "title": "Beta Memory",
            "description": "Remember release decisions locally",
            "repo": "https://github.com/example/beta",
            "sha": "b" * 40,
            "tier": "community",
            "category": "memory",
            "version": "1.0.0",
            "subdir": "",
            "platforms": ["linux", "macos"],
            "capabilities": {"provides_tools": ["beta_recall"], "provides_hooks": [], "requires_env": []},
        },
        {
            "name": "gamma-board",
            "title": "Gamma Board",
            "description": "Visual board for projects",
            "repo": "https://github.com/example/gamma",
            "sha": "c" * 40,
            "tier": "community",
            "category": "desktop",
            "version": "1.0.0",
            "subdir": "",
            "platforms": ["windows"],
            "capabilities": {"provides_tools": ["gamma_open"], "provides_hooks": [], "requires_env": []},
        },
    ]


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes-home"))
    monkeypatch.delenv("HERMES_PROFILE", raising=False)
    yield


def local_scan():
    return {"tools": [{"name": "local_existing"}], "plugins": []}


def test_validate_good_recipe():
    recipe = planner.compose_recipe(
        goal="Prepare release evidence",
        plugin_names=["alpha-tools"],
        catalog_entries=catalog_entries(),
        workflow=[{"id": "scan", "title": "Scan repo", "uses": ["alpha_scan"], "side_effects": ["read"], "approval": "normal"}],
    )
    result = recipes.validate_recipe(recipe, catalog_entries=catalog_entries(), local_scan=local_scan())
    assert result["valid"], result["errors"]
    assert result["summary"]["required_env"] == ["ALPHA_TOKEN"]
    assert result["normalized"]["plugins"][0]["sha"] == "a" * 40
    assert len(result["recipe_hash"]) == 64


def test_validate_rejects_secret_values_and_bad_sha():
    recipe = planner.compose_recipe(goal="x", plugin_names=["alpha-tools"], catalog_entries=catalog_entries())
    recipe["plugins"][0]["sha"] = "abc123"
    recipe["plugins"][0]["settings"] = {"api_key": "sk-test"}
    result = recipes.validate_recipe(recipe, catalog_entries=catalog_entries(), local_scan=local_scan())
    assert not result["valid"]
    assert any("secret-like value" in error for error in result["errors"])
    assert any("full 40-character" in error for error in result["errors"])


def test_validate_flags_unknown_workflow_tools_and_platform_conflicts():
    recipe = planner.compose_recipe(
        goal="x",
        plugin_names=["alpha-tools", "gamma-board"],
        catalog_entries=catalog_entries(),
        workflow=[{"id": "run", "title": "Run", "uses": ["hallucinated_tool"], "side_effects": ["unknown"]}],
    )
    result = recipes.validate_recipe(recipe, catalog_entries=catalog_entries(), local_scan=local_scan(), strict=True)
    assert not result["valid"]
    assert any("no common declared platform" in error for error in result["errors"])
    assert "run" in result["unknown_tool_uses"]


def test_save_and_load_recipe_round_trip():
    recipe = planner.compose_recipe(goal="round trip", plugin_names=["alpha-tools"], catalog_entries=catalog_entries())
    path = recipes.save_recipe(recipe)
    assert path.exists()
    loaded = recipes.load_recipe("round-trip")
    assert loaded["metadata"]["name"] == "round-trip"
    assert safe_load(path.read_text())["kind"] == recipes.KIND
    assert path.with_suffix(".json").exists()
    listed = recipes.list_recipes()
    assert listed and listed[0]["name"] == "round-trip"


def test_search_entries_ranks_capability_terms():
    results = search_entries(catalog_entries(), "release evidence repository scan", limit=2)
    assert results[0]["name"] == "alpha-tools"
    assert "alpha_scan" in results[0]["provides_tools"]


def test_plan_trial_writes_receipt_without_installing():
    recipe = planner.compose_recipe(goal="trial me", plugin_names=["alpha-tools"], catalog_entries=catalog_entries())
    receipt = trial.prepare_trial(recipe, execute=False)
    assert receipt["ok"]
    assert receipt["mode"] == "plan"
    assert not receipt["executed"]
    assert "--no-enable" in receipt["commands"][0]
    assert os.path.exists(os.path.join(receipt["trial_dir"], "receipt.json"))
    assert os.path.exists(os.path.join(receipt["trial_dir"], "recipe.yaml"))


def test_install_trial_requires_confirm():
    recipe = planner.compose_recipe(goal="trial me", plugin_names=["alpha-tools"], catalog_entries=catalog_entries())
    receipt = trial.prepare_trial(recipe, execute=True, confirm=False)
    assert not receipt["ok"]
    assert "confirm=true" in receipt["error"]


def test_trial_sanitizes_traversal_name_and_uses_pin():
    recipe = planner.compose_recipe(goal="trial me", plugin_names=["alpha-tools"], catalog_entries=catalog_entries())
    recipe["metadata"]["name"] = "../escape"
    receipt = trial.prepare_trial(recipe, execute=False)
    root = os.path.realpath(receipt["trial_dir"])
    base = os.path.realpath(str(store.trials_dir()))
    assert root.startswith(base + os.sep)
    assert receipt["commands"][0][4:6] == ["--ref", "a" * 40]


def test_save_recipe_refuses_silent_overwrite():
    recipe = planner.compose_recipe(goal="same goal", plugin_names=["alpha-tools"], catalog_entries=catalog_entries())
    recipes.save_recipe(recipe)
    try:
        recipes.save_recipe(recipe)
    except FileExistsError as exc:
        assert "already exists" in str(exc)
    else:
        raise AssertionError("save_recipe silently overwrote")


def test_catalog_pin_must_match_reviewed_sha_and_subdir():
    recipe = planner.compose_recipe(goal="pin check", plugin_names=["alpha-tools"], catalog_entries=catalog_entries())
    recipe["plugins"][0]["sha"] = "d" * 40
    recipe["plugins"][0]["subdir"] = "custom"
    result = recipes.validate_recipe(recipe, catalog_entries=catalog_entries(), local_scan=local_scan())
    assert not result["valid"]
    assert any("reviewed catalog pin" in error for error in result["errors"])
    assert any("subdir does not match" in error for error in result["errors"])


def test_scan_survives_malformed_skill_frontmatter():
    home = Path(os.environ["HERMES_HOME"])
    skill = home / "skills" / "bad" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\n- not\n- a mapping\n---\nbody\n", encoding="utf-8")
    scan = capabilities.scan_local(cwd=home)
    assert any(item["name"] == "bad" for item in scan["skills"])


def test_local_plugin_top_level_capabilities_are_validated():
    recipe = planner.compose_recipe(goal="local plugin", plugin_names=["alpha-tools"], catalog_entries=catalog_entries())
    recipe["plugins"][0]["name"] = "local-only"
    scan = {
        "tools": [],
        "plugins": [{
            "name": "local-only",
            "description": "local capability",
            "provides_tools": ["local_tool"],
            "provides_hooks": [],
            "requires_env": ["LOCAL_TOKEN"],
        }],
    }
    result = recipes.validate_recipe(recipe, catalog_entries=catalog_entries(), local_scan=scan)
    assert result["summary"]["required_env"] == ["LOCAL_TOKEN"]
    assert "local_tool" in result["normalized"]["plugins"][0].get("capabilities", []) or result["valid"]
