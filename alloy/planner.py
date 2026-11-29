"""Recipe composition helpers.

Alloy deliberately keeps the language model responsible for judgment. These
helpers provide deterministic scaffolding, ranking, and validation input — not
hidden autonomous installation or execution.
"""

from __future__ import annotations

import re
from typing import Any, Mapping

from . import catalog as catalog_mod
from .recipes import API_VERSION, KIND, normalize_recipe


def slugify(text: str, *, fallback: str = "mission") -> str:
    slug = re.sub(r"[^a-z0-9_-]+", "-", (text or "").lower()).strip("-_")
    slug = re.sub(r"[-_]{2,}", "-", slug)
    return (slug or fallback)[:80]


def shortlist_plugins(
    entries: list[dict[str, Any]],
    intent: str,
    *,
    max_plugins: int = 4,
    limit: int = 25,
) -> list[dict[str, Any]]:
    """Ranked shortlist with category diversity.

    This is only a candidate list for the agent/user; Alloy never treats it as
    permission to install anything.
    """
    ranked = catalog_mod.search_entries(entries, intent, limit=limit)
    selected: list[dict[str, Any]] = []
    used_categories: set[str] = set()
    for item in ranked:
        category = str(item.get("category") or "")
        if len(selected) < max_plugins and (category not in used_categories or len(selected) < 2):
            selected.append(item)
            used_categories.add(category)
        if len(selected) >= max_plugins:
            break
    return selected


def _workflow_item(item: Any, index: int) -> dict[str, Any]:
    if isinstance(item, str):
        return {
            "id": f"step-{index:02d}",
            "title": item,
            "uses": [],
            "side_effects": ["unknown"],
            "approval": "normal",
        }
    if isinstance(item, Mapping):
        step = dict(item)
        step.setdefault("id", f"step-{index:02d}")
        step.setdefault("title", step.get("id"))
        step.setdefault("uses", [])
        step.setdefault("side_effects", ["unknown"])
        step.setdefault("approval", "normal")
        return step
    raise ValueError(f"workflow item {index} must be a string or mapping")


def compose_recipe(
    *,
    goal: str,
    plugin_names: list[str],
    catalog_entries: list[dict[str, Any]],
    capabilities_required: list[str] | None = None,
    workflow: list[Any] | None = None,
    name: str = "",
    description: str = "",
    catalog_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    if not goal.strip():
        raise ValueError("compose needs a goal")
    entries = catalog_mod.by_name(catalog_entries)
    missing = [plugin for plugin in plugin_names if plugin not in entries]
    if missing:
        raise ValueError("unknown catalog plugin(s): " + ", ".join(sorted(missing)))

    plugins = []
    for plugin_name in plugin_names:
        entry = entries[plugin_name]
        plugins.append({
            "name": plugin_name,
            "repo": entry.get("repo") or "",
            "sha": entry.get("sha") or "",
            "subdir": entry.get("subdir") or "",
            "version": entry.get("version") or "",
            "tier": entry.get("tier") or "",
            "role": catalog_mod._compact(str(entry.get("description") or ""), 160),
            "required": True,
            "capabilities": [],
            "settings": {},
        })

    if workflow is None:
        workflow = [
            {
                "id": "assess",
                "title": "Assess inputs, credentials, and current state before changing anything",
                "uses": [],
                "side_effects": ["read"],
                "approval": "normal",
            },
            {
                "id": "execute",
                "title": "Execute the mission with the selected capability stack",
                "uses": [],
                "side_effects": ["unknown"],
                "approval": "required",
            },
            {
                "id": "verify",
                "title": "Verify outputs and record what the recipe did or did not prove",
                "uses": [],
                "side_effects": ["read"],
                "approval": "normal",
            },
        ]
    steps = [_workflow_item(item, index) for index, item in enumerate(workflow, start=1)]

    recipe = {
        "apiVersion": API_VERSION,
        "kind": KIND,
        "metadata": {
            "name": slugify(name or goal),
            "goal": goal.strip(),
            "description": description.strip(),
        },
        "capabilities_required": capabilities_required or [],
        "plugins": plugins,
        "workflow": steps,
        "unmet_requirements": [],
        "cleanup": {"mode": "ephemeral"},
        "provenance": {
            "generated_by": "hermes-alloy/0.1.0",
            "catalog": dict(catalog_meta or {}),
        },
    }
    return normalize_recipe(recipe)
