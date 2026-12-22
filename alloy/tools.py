"""The ``alloy`` agent tool."""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from . import capabilities, catalog as catalog_mod, planner, recipes, store, trial

TOOL_NAME = "alloy"
ACTIONS = (
    "scan", "catalog", "search", "compose", "validate", "save", "list", "show", "export", "trial",
)


def _json(payload: Any, *, limit: int = 28000) -> str:
    text = json.dumps(payload, ensure_ascii=False, indent=1)
    if len(text) <= limit:
        return text
    preview_length = max(0, limit - 800)
    while True:
        response = {
            "ok": bool(payload.get("ok")) if isinstance(payload, Mapping) else True,
            "truncated": True,
            "error": f"response exceeded {limit} characters; narrow the query or export the recipe to a path",
            "preview": text[:preview_length],
        }
        rendered = json.dumps(response, ensure_ascii=False, indent=1)
        if len(rendered) <= limit or preview_length == 0:
            return rendered
        preview_length = max(0, preview_length - (len(rendered) - limit) - 32)


def _fail(message: str, **extra: Any) -> str:
    payload = {"ok": False, "error": message}
    payload.update(extra)
    return _json(payload)


def _params(args: Any, kwargs: dict[str, Any]) -> dict[str, Any]:
    params = dict(args) if isinstance(args, Mapping) else {}
    params.update(kwargs)
    return params


def _config(ctx: Any, key: str, default: Any) -> Any:
    if ctx is None:
        return default
    try:
        return ctx.get_config(key, default=default)
    except Exception:
        return default


def _catalog(ctx: Any, refresh: bool = False) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    ttl = int(_config(ctx, "cache_ttl_seconds", catalog_mod.DEFAULT_TTL_SECONDS) or catalog_mod.DEFAULT_TTL_SECONDS)
    url = str(_config(ctx, "catalog_url", catalog_mod.LIVE_CATALOG_URL) or catalog_mod.LIVE_CATALOG_URL)
    path = str(_config(ctx, "catalog_path", "") or "")
    return catalog_mod.load_catalog(refresh=refresh, ttl_seconds=ttl, url=url, catalog_path=path)


def _local_scan(save: bool = True) -> dict[str, Any]:
    scan = capabilities.scan_local()
    if save:
        path = store.scans_dir() / "latest.json"
        store.atomic_write_json(path, scan)
        scan["scan_path"] = str(path)
    return scan


def _validate_payload(
    ctx: Any,
    payload: Any,
    strict: bool = False,
    require_current_pin: bool = True,
    require_catalog_entry: bool = False,
) -> dict[str, Any]:
    if isinstance(payload, str) and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,80}", payload.strip()):
        try:
            recipe = recipes.load_recipe(payload.strip())
        except FileNotFoundError:
            recipe = recipes.parse_recipe_payload(payload)
    else:
        recipe = recipes.parse_recipe_payload(payload)
    entries, meta = _catalog(ctx, refresh=False)
    scan = _local_scan(save=False)
    result = recipes.validate_recipe(
        recipe,
        catalog_entries=entries,
        local_scan=scan,
        strict=strict,
        require_current_pin=require_current_pin,
        require_catalog_entry=require_catalog_entry,
    )
    result["catalog"] = {key: value for key, value in meta.items() if key in {"source", "stale", "generated_at", "entry_count"}}
    return result


def _public_validation(result: Mapping[str, Any]) -> dict[str, Any]:
    public = copy.deepcopy(dict(result))
    public["normalized"] = recipes.redact_secret_values(public.get("normalized") or {})
    return public


def make_handler(ctx: Any = None):
    def alloy_tool(args: Any = None, **kwargs: Any) -> str:
        params = _params(args, kwargs)
        action = str(params.get("action") or "").strip().lower()
        if action not in ACTIONS:
            return _fail("action must be one of: " + ", ".join(ACTIONS))

        try:
            if action == "scan":
                scan = _local_scan(save=True)
                return _json({
                    "ok": True,
                    "action": action,
                    "summary": capabilities.scan_summary(scan, sample_limit=int(params.get("sample_limit") or 12)),
                    "scan_path": scan.get("scan_path"),
                })

            if action == "catalog":
                entries, meta = _catalog(ctx, refresh=bool(params.get("refresh")))
                return _json({"ok": True, "action": action, "catalog": meta, "count": len(entries)})

            if action == "search":
                intent = str(params.get("intent") or params.get("query") or params.get("goal") or "").strip()
                if not intent:
                    return _fail("search needs intent")
                entries, meta = _catalog(ctx, refresh=bool(params.get("refresh")))
                scan = _local_scan(save=False)
                installed = {str(item.get("name")) for item in scan.get("plugins") or [] if item.get("enabled")}
                results = catalog_mod.search_entries(
                    entries,
                    intent,
                    limit=int(params.get("limit") or 8),
                    category=str(params.get("category") or ""),
                    tier=str(params.get("tier") or ""),
                    installed=installed,
                )
                return _json({"ok": True, "action": action, "intent": intent, "results": results, "catalog": meta})

            if action == "compose":
                goal = str(params.get("goal") or "").strip()
                if not goal:
                    return _fail("compose needs goal")
                entries, meta = _catalog(ctx, refresh=False)
                plugin_names = [str(x) for x in (params.get("plugins") or params.get("plugin_names") or []) if str(x).strip()]
                auto = bool(params.get("auto_select"))
                shortlist = []
                if not plugin_names and auto:
                    max_plugins = int(params.get("max_plugins") or 3)
                    shortlist = planner.shortlist_plugins(entries, goal, max_plugins=max_plugins)
                    plugin_names = [str(item.get("name")) for item in shortlist]
                if not plugin_names:
                    return _fail("compose needs plugins=[catalog names], or auto_select=true")
                recipe = planner.compose_recipe(
                    goal=goal,
                    plugin_names=plugin_names,
                    catalog_entries=entries,
                    capabilities_required=[str(x) for x in (params.get("capabilities_required") or [])],
                    workflow=params.get("workflow") if isinstance(params.get("workflow"), list) else None,
                    name=str(params.get("name") or ""),
                    description=str(params.get("description") or ""),
                    catalog_meta={key: value for key, value in meta.items() if key in {"source", "generated_at", "entry_count"}},
                )
                internal_validation = _validate_payload(ctx, recipe, strict=bool(params.get("strict")))
                validation = _public_validation(internal_validation)
                response: dict[str, Any] = {
                    "ok": validation["valid"],
                    "action": action,
                    "recipe": validation["normalized"],
                    "validation": {key: value for key, value in validation.items() if key != "normalized"},
                }
                if shortlist:
                    response["auto_selected"] = shortlist
                if params.get("save") and validation["valid"]:
                    response["saved_path"] = str(recipes.save_recipe(
                        internal_validation["normalized"],
                        overwrite=bool(params.get("overwrite")),
                    ))
                elif params.get("save") and not validation["valid"]:
                    response["warning"] = "not saved because validation has errors"
                return _json(response)

            if action == "validate":
                payload = params.get("recipe") or params.get("recipe_path") or params.get("name")
                if not payload:
                    return _fail("validate needs recipe, recipe_path, or name")
                result = _public_validation(_validate_payload(ctx, payload, strict=bool(params.get("strict"))))
                return _json({"ok": result["valid"], "action": action, "validation": {key: value for key, value in result.items() if key != "normalized"}, "recipe": result["normalized"]})

            if action == "save":
                payload = params.get("recipe")
                if not payload:
                    return _fail("save needs recipe")
                result = _validate_payload(ctx, payload, strict=True)
                if not result["valid"]:
                    return _fail("recipe failed strict validation", validation={key: value for key, value in result.items() if key != "normalized"})
                path = recipes.save_recipe(result["normalized"], overwrite=bool(params.get("overwrite")))
                return _json({"ok": True, "action": action, "saved_path": str(path), "recipe_hash": result["recipe_hash"]})

            if action == "list":
                return _json({"ok": True, "action": action, "recipes": recipes.list_recipes()})

            if action in {"show", "export"}:
                name = str(params.get("name") or params.get("recipe") or "").strip()
                if not name:
                    return _fail(f"{action} needs name")
                recipe = recipes.load_recipe(name)
                if action == "export":
                    export_path = params.get("path")
                    if export_path:
                        target = Path(str(export_path)).expanduser()
                        store.atomic_write_json(target, recipes.redact_secret_values(recipes.normalize_recipe(recipe)))
                        return _json({"ok": True, "action": action, "path": str(target)})
                return _json({"ok": True, "action": action, "recipe": recipes.redact_secret_values(recipe)})

            if action == "trial":
                payload = params.get("recipe") or params.get("name")
                if not payload:
                    return _fail("trial needs recipe or name")
                recipe = recipes.load_recipe(str(payload)) if isinstance(payload, str) else recipes.parse_recipe_payload(payload)
                execute = str(params.get("mode") or "plan").lower() == "install" or bool(params.get("install"))
                validation = _validate_payload(
                    ctx,
                    recipe,
                    strict=False,
                    require_current_pin=execute,
                    require_catalog_entry=execute,
                )
                if not validation["valid"]:
                    return _fail(
                        "recipe failed validation; trial was not written",
                        validation={key: value for key, value in _public_validation(validation).items() if key != "normalized"},
                    )
                result = trial.prepare_trial(
                    validation["normalized"],
                    execute=execute,
                    confirm=bool(params.get("confirm")),
                    allow_deps=bool(params.get("allow_deps")),
                    timeout_seconds=int(params.get("timeout_seconds") or _config(ctx, "trial_timeout_seconds", 240) or 240),
                )
                result["validation_warnings"] = list(validation.get("warnings") or [])
                return _json({"ok": result.get("ok", False), "action": action, "trial": result})
        except Exception as exc:
            return _fail(f"{type(exc).__name__}: {exc}")
        return _fail("unreachable action dispatch")

    return alloy_tool


SCHEMA = {
    "name": TOOL_NAME,
    "description": (
        "Compose mission-specific Hermes plugin stacks without installing anything by default. "
        "Use scan for passive local capabilities, search to find catalog plugins by intent, compose to build a pinned multi-plugin Alloy recipe, "
        "validate to check pins/conflicts/secrets/risk, save/list/show/export for reusable recipes, and trial to write or optionally execute an isolated no-enable install plan. "
        "Never use trial install or permanent installation unless the user explicitly approved it; Alloy itself never enables plugins or bypasses Hermes approvals."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(ACTIONS)},
            "intent": {"type": "string", "description": "search: capability or mission need"},
            "query": {"type": "string"}, "goal": {"type": "string"},
            "plugins": {"type": "array", "items": {"type": "string"}},
            "auto_select": {"type": "boolean"}, "max_plugins": {"type": "integer"},
            "capabilities_required": {"type": "array", "items": {"type": "string"}},
            "workflow": {"type": "array", "items": {"type": "object"}},
            "name": {"type": "string"}, "description": {"type": "string"},
            "recipe": {"type": "object"}, "recipe_path": {"type": "string"},
            "refresh": {"type": "boolean"}, "strict": {"type": "boolean"}, "save": {"type": "boolean"},
            "overwrite": {"type": "boolean"},
            "limit": {"type": "integer"}, "category": {"type": "string"}, "tier": {"type": "string"},
            "path": {"type": "string"}, "mode": {"type": "string", "enum": ["plan", "install"]},
            "install": {"type": "boolean"}, "confirm": {"type": "boolean"}, "allow_deps": {"type": "boolean"},
            "timeout_seconds": {"type": "integer"}, "sample_limit": {"type": "integer"},
        },
        "required": ["action"],
    },
}
