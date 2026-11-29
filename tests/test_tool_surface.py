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
