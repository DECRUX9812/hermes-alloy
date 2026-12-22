import json

from alloy.plugin import register
from alloy.tools import make_handler


class Ctx:
    def __init__(self, catalog_path=""):
        self.catalog_path = catalog_path
        self.calls = []

    def get_config(self, key, default=None):
        if key == "catalog_path":
            return self.catalog_path
        return default

    def register_tool(self, **kwargs):
        self.calls.append(("tool", kwargs))

    def register_command(self, *args, **kwargs):
        self.calls.append(("command", args, kwargs))

    def register_cli_command(self, **kwargs):
        self.calls.append(("cli", kwargs))


def write_catalog(tmp_path):
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps({
        "generated_at": "test",
        "entries": [{
            "name": "alpha-tools",
            "title": "Alpha Tools",
            "description": "Inspect repositories and prepare release evidence",
            "repo": "https://github.com/example/alpha",
            "sha": "a" * 40,
            "tier": "community",
            "category": "tools",
            "capabilities": {"provides_tools": ["alpha_scan"], "requires_env": ["ALPHA_TOKEN"]},
        }],
    }))
    return str(path)


def test_register_surface():
    ctx = Ctx()
    register(ctx)
    names = [call[0] for call in ctx.calls]
    assert "tool" in names
    assert "command" in names
    assert "cli" in names


def test_search_and_compose_through_tool(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    handler = make_handler(Ctx(write_catalog(tmp_path)))
    search = json.loads(handler({"action": "search", "intent": "release evidence scan"}))
    assert search["ok"]
    assert search["results"][0]["name"] == "alpha-tools"

    composed = json.loads(handler({
        "action": "compose",
        "goal": "Prepare release evidence",
        "plugins": ["alpha-tools"],
        "workflow": [{"id": "scan", "title": "Scan", "uses": ["alpha_scan"], "side_effects": ["read"], "approval": "normal"}],
    }))
    assert composed["ok"], composed
    assert composed["validation"]["summary"]["required_env"] == ["ALPHA_TOKEN"]

    listing = json.loads(handler({"action": "list"}))
    assert listing["ok"]


def test_validate_saved_name_and_redacts_secret(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    handler = make_handler(Ctx(write_catalog(tmp_path)))
    composed = json.loads(handler({
        "action": "compose",
        "goal": "saved validation",
        "plugins": ["alpha-tools"],
        "save": True,
    }))
    assert composed["ok"], composed
    validated = json.loads(handler({"action": "validate", "name": "saved-validation"}))
    assert validated["ok"], validated

    bad = composed["recipe"]
    bad["plugins"][0]["settings"] = {"api_key": "sk-live-secret"}
    rejected = json.loads(handler({"action": "validate", "recipe": bad}))
    assert not rejected["ok"]
    assert "sk-live-secret" not in json.dumps(rejected)
    assert "[redacted]" in json.dumps(rejected)


def test_large_tool_response_remains_valid_json(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    handler = make_handler(Ctx(write_catalog(tmp_path)))
    huge = {"action": "export", "recipe": {"x": "y"}}
    # Exercise the internal boundary directly; json.loads must never fail.
    from alloy.tools import _json
    payload = json.loads(_json({"ok": True, "data": "x" * 40000}, limit=1000))
    assert payload["truncated"] is True
    assert payload["ok"] is True
    assert isinstance(payload["preview"], str)
    assert handler


def test_registered_cli_and_slash_handlers_keep_plugin_ctx(tmp_path):
    ctx = Ctx(write_catalog(tmp_path))
    register(ctx)
    command_call = next(call for call in ctx.calls if call[0] == "command")
    slash_handler = command_call[2]["handler"]
    assert slash_handler is not None
    cli_call = next(call for call in ctx.calls if call[0] == "cli")
    cli_handler = cli_call[1]["handler_fn"]
    assert cli_handler is not None
    assert slash_handler.__closure__ or cli_handler.__closure__


def test_compose_save_preserves_unredacted_workflow_and_honors_overwrite(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    handler = make_handler(Ctx(write_catalog(tmp_path)))
    payload = {
        "action": "compose",
        "goal": "preserve workflow values",
        "plugins": ["alpha-tools"],
        "workflow": [{"id": "scan", "title": "Scan", "uses": ["alpha_scan"], "side_effects": ["read"], "approval": "normal", "token_budget": 500}],
        "save": True,
    }
    first = json.loads(handler(payload))
    assert first["ok"], first
    from alloy.recipes import load_recipe
    saved = load_recipe("preserve-workflow-values")
    assert saved["workflow"][0]["token_budget"] == 500

    duplicate = json.loads(handler(payload))
    assert not duplicate["ok"] or "already exists" in json.dumps(duplicate)
    payload["overwrite"] = True
    replaced = json.loads(handler(payload))
    assert replaced["ok"], replaced
    assert "saved_path" in replaced


def test_json_truncation_stays_within_limit():
    from alloy.tools import _json
    rendered = _json({"ok": True, "data": 'x"\\\n' * 5000}, limit=1000)
    assert len(rendered) <= 1000
    assert json.loads(rendered)["truncated"] is True


def test_trial_refuses_unreviewed_sha_before_writing(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    handler = make_handler(Ctx(write_catalog(tmp_path)))
    composed = json.loads(handler({"action": "compose", "goal": "trial safety", "plugins": ["alpha-tools"]}))
    recipe = composed["recipe"]
    recipe["plugins"][0]["sha"] = "d" * 40
    result = json.loads(handler({"action": "trial", "recipe": recipe, "mode": "install", "confirm": True}))
    assert not result["ok"]
    assert "failed validation" in result["error"]
    assert "reviewed catalog pin" in json.dumps(result)


def test_compose_never_autosaves_workflow_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    handler = make_handler(Ctx(write_catalog(tmp_path)))
    result = json.loads(handler({
        "action": "compose",
        "goal": "workflow secret safety",
        "plugins": ["alpha-tools"],
        "workflow": [{"id": "scan", "title": "Scan", "uses": ["alpha_scan"], "side_effects": ["read"], "approval": "normal", "api_key": "sk-workflow-secret"}],
        "save": True,
    }))
    assert not result["ok"]
    assert "secret-like value" in json.dumps(result)
    assert "sk-workflow-secret" not in json.dumps(result)
    assert not (tmp_path / "home" / "plugin-data" / "alloy" / "recipes" / "workflow-secret-safety.yaml").exists()


def test_plan_trial_allows_historical_pin_but_install_defaults_to_current(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    handler = make_handler(Ctx(write_catalog(tmp_path)))
    composed = json.loads(handler({"action": "compose", "goal": "historical pin", "plugins": ["alpha-tools"]}))
    recipe = composed["recipe"]
    recipe["plugins"][0]["sha"] = "d" * 40
    planned = json.loads(handler({"action": "trial", "recipe": recipe, "mode": "plan"}))
    assert planned["ok"], planned
    assert planned["trial"]["commands"][0][4:6] == ["--ref", "d" * 40]
    install = json.loads(handler({"action": "trial", "recipe": recipe, "mode": "install", "confirm": True}))
    assert not install["ok"]


def test_trial_handles_yaml_datetime_and_overlap_as_warning(tmp_path, monkeypatch):
    import datetime
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    handler = make_handler(Ctx(write_catalog(tmp_path)))
    composed = json.loads(handler({"action": "compose", "goal": "datetime trial", "plugins": ["alpha-tools"]}))
    recipe = composed["recipe"]
    recipe["metadata"]["created_at"] = datetime.datetime(2026, 1, 1, 0, 0, 0)
    planned = json.loads(handler({"action": "trial", "recipe": recipe, "mode": "plan"}))
    assert planned["ok"], planned
    assert planned["trial"]["mode"] == "plan"


def test_numeric_credentials_are_rejected_but_structured_token_budgets_pass(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    handler = make_handler(Ctx(write_catalog(tmp_path)))
    composed = json.loads(handler({"action": "compose", "goal": "secret scalar handling", "plugins": ["alpha-tools"]}))
    recipe = composed["recipe"]
    recipe["workflow"][0]["token_budget"] = {"input": 500, "output": 200}
    ok = json.loads(handler({"action": "validate", "recipe": recipe}))
    assert ok["ok"], ok
    recipe["workflow"][0]["password"] = 123456
    bad = json.loads(handler({"action": "validate", "recipe": recipe}))
    assert not bad["ok"]
    assert "123456" not in json.dumps(bad)


def test_json_key_collision_is_not_silently_saved():
    from alloy.store import jsonable
    try:
        jsonable({"settings": {1: "numeric", "1": "string"}})
    except ValueError as exc:
        assert "collide" in str(exc)
    else:
        raise AssertionError("colliding YAML keys were silently discarded")


def test_trial_receipt_includes_validation_warnings(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    handler = make_handler(Ctx(write_catalog(tmp_path)))
    composed = json.loads(handler({"action": "compose", "goal": "warning receipt", "plugins": ["alpha-tools"]}))
    recipe = composed["recipe"]
    recipe["plugins"][0]["sha"] = "d" * 40
    planned = json.loads(handler({"action": "trial", "recipe": recipe, "mode": "plan"}))
    assert planned["ok"], planned
    assert any("current reviewed catalog pin" in warning for warning in planned["trial"]["validation_warnings"])


def test_camel_case_credentials_are_rejected_and_redacted(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    handler = make_handler(Ctx(write_catalog(tmp_path)))
    composed = json.loads(handler({"action": "compose", "goal": "camel credentials", "plugins": ["alpha-tools"]}))
    recipe = composed["recipe"]
    recipe["workflow"][0]["clientSecret"] = "camel-secret"
    recipe["workflow"][0]["privateKey"] = 123456
    bad = json.loads(handler({"action": "validate", "recipe": recipe}))
    assert not bad["ok"]
    rendered = json.dumps(bad)
    assert "camel-secret" not in rendered
    assert "123456" not in rendered


def test_install_trial_rejects_local_plugin_without_catalog_entry(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    plugin_dir = tmp_path / "home" / "plugins" / "local-only"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "plugin.yaml").write_text("name: local-only\nversion: 1.0.0\n", encoding="utf-8")
    handler = make_handler(Ctx(write_catalog(tmp_path)))
    recipe = {
        "apiVersion": "alloy/v1",
        "kind": "MissionStack",
        "metadata": {"name": "local-trial", "goal": "local"},
        "plugins": [{"name": "local-only"}],
        "workflow": [],
    }
    validated = json.loads(handler({"action": "validate", "recipe": recipe}))
    assert validated["ok"], validated
    planned = json.loads(handler({"action": "trial", "recipe": recipe, "mode": "plan"}))
    assert planned["ok"], planned
    install = json.loads(handler({"action": "trial", "recipe": recipe, "mode": "install", "confirm": True}))
    assert not install["ok"]
    assert "catalog" in json.dumps(install).lower()


def test_secret_values_in_free_text_are_rejected_and_redacted(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    handler = make_handler(Ctx(write_catalog(tmp_path)))
    composed = json.loads(handler({"action": "compose", "goal": "secret value", "plugins": ["alpha-tools"]}))
    recipe = composed["recipe"]
    secret = "sk-live-abcdefgh12345678"
    recipe["workflow"][0]["title"] = f"Post with key {secret}"
    bad = json.loads(handler({"action": "validate", "recipe": recipe}))
    assert not bad["ok"]
    rendered = json.dumps(bad)
    assert secret not in rendered
    assert "[redacted]" in rendered
    saved = json.loads(handler({"action": "save", "recipe": recipe}))
    assert not saved["ok"]
    assert not (tmp_path / "home" / "plugin-data" / "alloy" / "recipes" / "secret-value.yaml").exists()
    from alloy.recipes import save_recipe
    try:
        save_recipe(recipe)
    except ValueError as exc:
        assert "secret-like" in str(exc)
    else:
        raise AssertionError("save_recipe wrote a recipe containing a secret value")
