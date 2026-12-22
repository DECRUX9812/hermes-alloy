"""Local capability inventory.

The scan is deliberately passive: it never runs tool availability checks, never
loads plugin code, and never probes credentials or network services.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Mapping

from . import store
from .yamlutil import safe_load


def _compact(text: str, limit: int = 220) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _load_yaml_file(path: Path) -> dict[str, Any]:
    try:
        payload = safe_load(path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else {}
    except Exception:
        return {}


def _config(home: Path) -> dict[str, Any]:
    return _load_yaml_file(home / "config.yaml")


def _iter_plugin_dirs(home: Path, cwd: Path) -> list[tuple[str, Path]]:
    roots = [
        ("profile", home / "plugins"),
        ("project", cwd / ".hermes" / "plugins"),
    ]
    found: list[tuple[str, Path]] = []
    seen: set[Path] = set()
    for origin, root in roots:
        if not root.is_dir():
            continue
        for child in sorted(root.iterdir()):
            try:
                resolved = child.resolve()
            except OSError:
                resolved = child
            if not child.is_dir() or resolved in seen:
                continue
            if (child / "plugin.yaml").is_file() or (child / "plugin.json").is_file() or (child / "__init__.py").is_file():
                seen.add(resolved)
                found.append((origin, child))
    return found


def _scan_installed_plugins(home: Path, cwd: Path) -> list[dict[str, Any]]:
    plugins: list[dict[str, Any]] = []
    for origin, path in _iter_plugin_dirs(home, cwd):
        manifest = _load_yaml_file(path / "plugin.yaml")
        caps = manifest.get("capabilities") if isinstance(manifest.get("capabilities"), dict) else manifest
        plugins.append({
            "name": str(manifest.get("name") or path.name),
            "path": str(path),
            "origin": origin,
            "version": str(manifest.get("version") or ""),
            "kind": str(manifest.get("kind") or ""),
            "description": _compact(str(manifest.get("description") or ""), 240),
            "provides_tools": _string_list(caps.get("provides_tools") if isinstance(caps, dict) else []),
            "provides_hooks": _string_list(caps.get("provides_hooks") if isinstance(caps, dict) else []),
            "requires_env": _string_list(caps.get("requires_env") if isinstance(caps, dict) else []),
        })
    return plugins


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    result = []
    for item in value:
        if isinstance(item, str):
            result.append(item)
        elif isinstance(item, dict) and item.get("name"):
            result.append(str(item["name"]))
    return result


def _scan_registry_tools(include_schemas: bool = False) -> list[dict[str, Any]]:
    try:
        from tools.registry import registry  # type: ignore

        entries = registry.get_all_entries()
    except Exception:
        return []
    tools: list[dict[str, Any]] = []
    for entry in entries:
        schema = getattr(entry, "schema", None) if include_schemas else None
        if isinstance(schema, dict):
            params = schema.get("parameters") if isinstance(schema.get("parameters"), dict) else {}
            schema_summary = {
                "required": params.get("required") or [],
                "properties": sorted((params.get("properties") or {}).keys()) if isinstance(params.get("properties"), dict) else [],
            }
        else:
            schema_summary = None
        handler = getattr(entry, "handler", None)
        module = str(getattr(handler, "__module__", "") or "")
        raw_description = str(getattr(entry, "description", "") or "")
        if not raw_description and isinstance(schema, dict):
            raw_description = str(schema.get("description") or "")
        tools.append({
            "name": str(getattr(entry, "name", "")),
            "toolset": str(getattr(entry, "toolset", "") or ""),
            "description": _compact(raw_description),
            "requires_env": _string_list(getattr(entry, "requires_env", []) or []),
            "module": module,
            "availability": "not-probed",
            "schema": schema_summary,
        })
    return [tool for tool in tools if tool["name"]]


def _skill_frontmatter(path: Path) -> dict[str, str]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")[:4096]
    except OSError:
        return {}
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end < 0:
        return {}
    data = _load_yaml_text(text[3:end]) or {}
    if not isinstance(data, dict):
        data = {}
    return {
        "name": str(data.get("name") or path.parent.name),
        "description": _compact(str(data.get("description") or ""), 180),
    }


def _load_yaml_text(text: str) -> Any:
    try:
        return safe_load(text)
    except Exception:
        return {}


def _scan_skills(home: Path, cwd: Path) -> list[dict[str, Any]]:
    try:
        from tools.skills_tool import find_all_skills  # type: ignore

        skills = find_all_skills(skip_disabled=True)
        return [
            {
                "name": str(item.get("name") or ""),
                "description": _compact(str(item.get("description") or ""), 180),
                "category": str(item.get("category") or ""),
                "source": "hermes-skill-index",
            }
            for item in skills
            if isinstance(item, dict) and item.get("name")
        ]
    except Exception:
        pass

    roots = [home / "skills", cwd / ".hermes" / "skills", cwd / "skills"]
    skills: list[dict[str, Any]] = []
    seen: set[str] = set()
    for root in roots:
        if not root.is_dir():
            continue
        for skill_md in sorted(root.glob("**/SKILL.md")):
            meta = _skill_frontmatter(skill_md)
            name = meta.get("name") or skill_md.parent.name
            if name in seen:
                continue
            seen.add(name)
            skills.append({
                "name": name,
                "description": meta.get("description", ""),
                "category": skill_md.parent.parent.name if skill_md.parent.parent != root else "",
                "source": str(root),
            })
    return skills


def scan_local(*, include_schemas: bool = False, cwd: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    home = store.hermes_home()
    cwd_path = Path(cwd or os.getcwd()).expanduser()
    cfg = _config(home)
    plugins_cfg = cfg.get("plugins") if isinstance(cfg.get("plugins"), dict) else {}
    enabled = plugins_cfg.get("enabled") if isinstance(plugins_cfg, dict) else []
    enabled_names = set(_string_list(enabled if isinstance(enabled, list) else []))
    mcp_servers = cfg.get("mcp_servers") if isinstance(cfg.get("mcp_servers"), dict) else {}

    installed_plugins = _scan_installed_plugins(home, cwd_path)
    for plugin in installed_plugins:
        plugin["enabled"] = plugin["name"] in enabled_names or Path(plugin["path"]).name in enabled_names

    tools = _scan_registry_tools(include_schemas=include_schemas)
    skills = _scan_skills(home, cwd_path)
    mcp = [
        {
            "name": str(name),
            "transport": str((value or {}).get("transport") or ("stdio" if isinstance(value, dict) and value.get("command") else "remote")),
            "trust": str((value or {}).get("trust") or "full"),
        }
        for name, value in sorted(mcp_servers.items())
        if isinstance(value, dict)
    ]

    return {
        "schema_version": "alloy.local-scan/v1",
        "home": str(home),
        "cwd": str(cwd_path),
        "tools": tools,
        "plugins": installed_plugins,
        "skills": skills,
        "mcp_servers": mcp,
        "config": {
            "enabled_plugins": sorted(enabled_names),
            "memory_provider": str(((cfg.get("memory") or {}) if isinstance(cfg.get("memory"), dict) else {}).get("provider") or ""),
            "model_provider": str(((cfg.get("model") or {}) if isinstance(cfg.get("model"), dict) else {}).get("provider") or ""),
        },
        "counts": {
            "tools": len(tools),
            "plugins": len(installed_plugins),
            "enabled_plugins": sum(1 for item in installed_plugins if item.get("enabled")),
            "skills": len(skills),
            "mcp_servers": len(mcp),
        },
        "notes": [
            "passive scan: tool check_fn probes were not run",
            "plugin code was not imported or executed",
        ],
    }


def scan_summary(scan: Mapping[str, Any], *, sample_limit: int = 12) -> dict[str, Any]:
    tools = list(scan.get("tools") or [])
    plugins = list(scan.get("plugins") or [])
    skills = list(scan.get("skills") or [])
    return {
        "counts": scan.get("counts") or {},
        "enabled_plugins": (scan.get("config") or {}).get("enabled_plugins") or [],
        "tool_sample": sorted(str(item.get("name")) for item in tools if item.get("name"))[:sample_limit],
        "plugin_sample": sorted(str(item.get("name")) for item in plugins if item.get("name"))[:sample_limit],
        "skill_sample": sorted(str(item.get("name")) for item in skills if item.get("name"))[:sample_limit],
        "mcp_servers": scan.get("mcp_servers") or [],
        "notes": scan.get("notes") or [],
    }
