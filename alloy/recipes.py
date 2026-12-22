"""Alloy recipe schema, validation, and local storage."""

from __future__ import annotations

import copy
import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any, Mapping

from . import catalog as catalog_mod
from . import store
from .yamlutil import safe_dump, safe_load

API_VERSION = "alloy/v1"
KIND = "MissionStack"
MAX_PLUGINS_HARD = 20
MAX_PLUGINS_RECOMMENDED = 8
_SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]{0,80}$")
_SIDE_EFFECTS = {"read", "write", "external_write", "publish", "spend", "destructive", "unknown"}
_APPROVALS = {"normal", "required"}
_SECRET_KEYWORDS = {
    "token", "secret", "password", "api_key", "apikey", "private_key",
    "credential", "credentials", "access_token", "auth_token", "client_secret",
}
_SECRET_SUFFIXES = ("_token", "_secret", "_password", "_api_key", "_private_key", "_credential", "_credentials")
_SECRET_VALUE_PATTERNS = (
    re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{8,}"),
    re.compile(r"(?<![A-Za-z0-9])sk_(?:live|test)_[A-Za-z0-9]{8,}"),
    re.compile(r"(?<![A-Za-z0-9])gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"(?<![A-Za-z0-9])github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"(?<![A-Za-z0-9])xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"(?<![A-Za-z0-9])AKIA[0-9A-Z]{16}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9])AIza[0-9A-Za-z_-]{35}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]{16,}=*"),
    re.compile(r"https?://[^/\s:@]+:[^/\s@]+@"),
    re.compile(r"(?i)[?&](?:token|api_key|apikey|access_token|secret|password|auth|key)=[^&\s]+"),
    re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
)


def _secret_key(key: Any) -> bool:
    normalized = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", str(key).strip()).lower().replace("-", "_")
    return normalized in _SECRET_KEYWORDS or normalized.endswith(_SECRET_SUFFIXES)


def _secret_value(value: str) -> bool:
    return any(pattern.search(value) for pattern in _SECRET_VALUE_PATTERNS)

_RISK_TERMS = {
    "network": ("network", "hosted", "cloud", "api", "server", "http", "remote"),
    "spend": ("spend", "paid", "payment", "purchase", "credits", "costly", "trade", "balance"),
    "publish": ("publish", "post publicly", "publicly", "send message", "posts publish", "public action"),
    "destructive": ("delete", "destroy", "overwrite", "remove", "reset", "drop", "destructive"),
    "external_write": ("write", "writes", "create", "update", "schedule", "deploy", "merge", "push"),
    "remote_unpinned": ("tool list comes from", "server at runtime", "not covered by the pinned", "remote server at runtime"),
}


def _compact_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value if str(item).strip()]
    return []


def normalize_recipe(raw: Mapping[str, Any]) -> dict[str, Any]:
    recipe = copy.deepcopy(dict(raw))
    metadata = recipe.get("metadata") if isinstance(recipe.get("metadata"), dict) else {}
    recipe["metadata"] = metadata
    metadata.setdefault("name", "")
    metadata.setdefault("goal", "")
    metadata.setdefault("created_at", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))

    plugins = []
    for item in recipe.get("plugins") or []:
        if isinstance(item, str):
            item = {"name": item}
        if isinstance(item, dict):
            normalized = dict(item)
            normalized["name"] = str(normalized.get("name") or "").strip()
            normalized.setdefault("required", True)
            normalized.setdefault("role", "")
            normalized.setdefault("capabilities", [])
            normalized.setdefault("settings", {})
            plugins.append(normalized)
    recipe["plugins"] = plugins

    workflow = []
    for index, item in enumerate(recipe.get("workflow") or [], start=1):
        if isinstance(item, str):
            item = {"title": item}
        if isinstance(item, dict):
            step = dict(item)
            step.setdefault("id", f"step-{index:02d}")
            step.setdefault("title", step.get("id", f"step-{index:02d}"))
            step["uses"] = _compact_list(step.get("uses"))
            step["side_effects"] = _compact_list(step.get("side_effects")) or ["unknown"]
            step.setdefault("approval", "normal")
            workflow.append(step)
    recipe["workflow"] = workflow
    recipe["capabilities_required"] = _compact_list(recipe.get("capabilities_required"))
    recipe["unmet_requirements"] = _compact_list(recipe.get("unmet_requirements"))
    return store.jsonable(recipe)


def recipe_fingerprint(recipe: Mapping[str, Any]) -> str:
    payload = copy.deepcopy(dict(recipe))
    provenance = payload.get("provenance")
    if isinstance(provenance, dict):
        provenance.pop("recipe_hash", None)
    canonical = json.dumps(store.jsonable(payload), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _repo_key(value: str) -> str:
    value = (value or "").strip().lower().rstrip("/")
    if value.endswith(".git"):
        value = value[:-4]
    return value


def _secretish_value(value: Any) -> bool:
    return value not in (None, "", [], {})


def _scan_secret_values(value: Any, path: str = "recipe") -> list[str]:
    problems: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            child_path = f"{path}.{key}"
            if _secret_key(key) and _secretish_value(child):
                problems.append(child_path)
            elif isinstance(child, str):
                if _secret_value(child):
                    problems.append(child_path)
            else:
                problems.extend(_scan_secret_values(child, child_path))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            child_path = f"{path}[{index}]"
            if isinstance(child, str):
                if _secret_value(child):
                    problems.append(child_path)
            else:
                problems.extend(_scan_secret_values(child, child_path))
    elif isinstance(value, str) and _secret_value(value):
        problems.append(path)
    return problems


def redact_secret_values(value: Any) -> Any:
    """Return a copy with secret-looking keys and values replaced for display."""
    if isinstance(value, dict):
        redacted: dict[str, Any] = {}
        for key, child in value.items():
            if _secret_key(key) and _secretish_value(child):
                redacted[str(key)] = "[redacted]"
            else:
                redacted[str(key)] = redact_secret_values(child)
        return redacted
    if isinstance(value, list):
        return [redact_secret_values(item) for item in value]
    if isinstance(value, str) and _secret_value(value):
        return "[redacted]"
    return value


def _risk_from_text(text: str) -> dict[str, bool]:
    lowered = (text or "").lower()
    return {risk: any(term in lowered for term in terms) for risk, terms in _RISK_TERMS.items()}


def _merge_risk(target: dict[str, bool], source: Mapping[str, bool]) -> None:
    for key, value in source.items():
        target[key] = bool(target.get(key) or value)


def validate_recipe(
    raw: Mapping[str, Any],
    *,
    catalog_entries: list[dict[str, Any]] | None = None,
    local_scan: Mapping[str, Any] | None = None,
    strict: bool = False,
    require_current_pin: bool = True,
    require_catalog_entry: bool = False,
) -> dict[str, Any]:
    recipe = normalize_recipe(raw)
    errors: list[str] = []
    warnings: list[str] = []
    normalized = copy.deepcopy(recipe)

    if str(recipe.get("apiVersion") or "") != API_VERSION:
        errors.append(f"apiVersion must be {API_VERSION!r}")
    if str(recipe.get("kind") or "") != KIND:
        errors.append(f"kind must be {KIND!r}")

    metadata = recipe.get("metadata") or {}
    name = str(metadata.get("name") or "")
    goal = str(metadata.get("goal") or "")
    if not _SLUG.match(name):
        errors.append("metadata.name must be a lowercase slug (letters, digits, '-' or '_')")
    if not goal.strip():
        errors.append("metadata.goal is required")

    plugins = recipe.get("plugins") or []
    workflow = recipe.get("workflow") or []
    if len(plugins) > MAX_PLUGINS_HARD:
        errors.append(f"recipe has {len(plugins)} plugins; hard maximum is {MAX_PLUGINS_HARD}")
    elif len(plugins) > MAX_PLUGINS_RECOMMENDED:
        warnings.append(f"recipe has {len(plugins)} plugins; Alloy recipes should usually stay at {MAX_PLUGINS_RECOMMENDED} or fewer")

    names = [str(item.get("name") or "") for item in plugins]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        errors.append("duplicate plugins: " + ", ".join(duplicates))
    for item in plugins:
        plugin_name = str(item.get("name") or "")
        if not _SLUG.match(plugin_name):
            errors.append(f"plugin name {plugin_name!r} is not a valid slug")
    for path in _scan_secret_values(recipe):
        errors.append(f"secret-like value in {path}; recipe files must never contain credentials")

    step_ids = [str(step.get("id") or "") for step in workflow]
    duplicate_steps = sorted({step_id for step_id in step_ids if step_ids.count(step_id) > 1})
    if duplicate_steps:
        errors.append("duplicate workflow step ids: " + ", ".join(duplicate_steps))
    for step in workflow:
        step_id = str(step.get("id") or "")
        if not _SLUG.match(step_id):
            errors.append(f"workflow step id {step_id!r} is not a valid slug")
        bad_effects = sorted(set(step.get("side_effects") or []) - _SIDE_EFFECTS)
        if bad_effects:
            errors.append(f"workflow step {step_id}: unknown side_effects {', '.join(bad_effects)}")
        if str(step.get("approval") or "normal") not in _APPROVALS:
            errors.append(f"workflow step {step_id}: approval must be one of {sorted(_APPROVALS)}")

    entries_by_name = catalog_mod.by_name(catalog_entries or [])
    local_plugins = {str(item.get("name")): item for item in ((local_scan or {}).get("plugins") or [])}
    local_tool_names = {str(item.get("name")) for item in ((local_scan or {}).get("tools") or []) if item.get("name")}

    selected_entries: dict[str, dict[str, Any]] = {}
    missing: list[str] = []
    required_env: set[str] = set()
    tool_providers: dict[str, list[str]] = {}
    hook_providers: dict[str, list[str]] = {}
    risk: dict[str, bool] = {}
    platform_sets: list[tuple[str, set[str]]] = []
    memory_like: list[str] = []

    for index, item in enumerate(normalized.get("plugins") or []):
        plugin_name = str(item.get("name") or "")
        entry = entries_by_name.get(plugin_name)
        repo_present = "repo" in item
        sha_present = "sha" in item
        subdir_present = "subdir" in item
        provided_repo = str(item.get("repo") or "").strip()
        provided_sha = str(item.get("sha") or "").strip()
        provided_subdir = str(item.get("subdir") or "").strip()
        if entry is not None:
            selected_entries[plugin_name] = entry
            normalized["plugins"][index].setdefault("repo", entry.get("repo") or "")
            normalized["plugins"][index].setdefault("sha", entry.get("sha") or "")
            normalized["plugins"][index].setdefault("subdir", entry.get("subdir") or "")
            normalized["plugins"][index].setdefault("tier", entry.get("tier") or "")
            normalized["plugins"][index].setdefault("version", entry.get("version") or "")
            if not item.get("role"):
                normalized["plugins"][index]["role"] = catalog_mod._compact(str(entry.get("description") or ""), 140)
        elif plugin_name in local_plugins:
            selected_entries[plugin_name] = local_plugins[plugin_name]
            normalized["plugins"][index].setdefault("source", "local")
            if require_catalog_entry:
                errors.append(f"plugin {plugin_name}: install trials require a reviewed catalog entry with an exact sha")
            else:
                warnings.append(f"plugin {plugin_name}: local plugin is not pinned to a reviewed catalog SHA")
        else:
            missing.append(plugin_name)
            continue

        selected = selected_entries[plugin_name]
        catalog_repo = str(selected.get("repo") or "")
        if repo_present and provided_repo and catalog_repo and _repo_key(provided_repo) != _repo_key(catalog_repo):
            errors.append(f"plugin {plugin_name}: repo does not match catalog entry")
        catalog_sha = str(selected.get("sha") or "").strip()
        if entry is not None:
            if not sha_present or not provided_sha:
                errors.append(f"plugin {plugin_name}: catalog plugins must explicitly pin an exact sha")
            elif not catalog_mod.valid_sha(provided_sha):
                errors.append(f"plugin {plugin_name}: sha must be a full 40-character commit SHA")
            elif provided_sha.lower() != catalog_sha.lower():
                message = f"plugin {plugin_name}: sha does not match the current reviewed catalog pin"
                if require_current_pin:
                    errors.append(message)
                else:
                    warnings.append(message + "; trial will use the recipe pin explicitly")
        elif provided_sha and not catalog_mod.valid_sha(provided_sha):
            errors.append(f"plugin {plugin_name}: sha must be a full 40-character commit SHA")
        catalog_subdir = str(selected.get("subdir") or "")
        if entry is not None and subdir_present and provided_subdir != catalog_subdir:
            errors.append(f"plugin {plugin_name}: subdir does not match catalog entry")

        caps = selected.get("capabilities") if isinstance(selected.get("capabilities"), dict) else {}
        for env_name in catalog_mod.entry_capability_list(selected, "requires_env"):
            required_env.add(env_name)
        for tool in catalog_mod.entry_capability_list(selected, "provides_tools"):
            tool_providers.setdefault(tool, []).append(plugin_name)
        for hook in catalog_mod.entry_capability_list(selected, "provides_hooks"):
            hook_providers.setdefault(hook, []).append(plugin_name)

        _merge_risk(risk, _risk_from_text(str(selected.get("description") or "")))
        platforms = selected.get("platforms") or []
        if isinstance(platforms, list) and platforms:
            platform_sets.append((plugin_name, {str(platform) for platform in platforms}))
        if str(selected.get("category") or "") == "memory":
            memory_like.append(plugin_name)

    if missing:
        errors.append("plugins not found in catalog or local scan: " + ", ".join(sorted(missing)))

    duplicate_tools = {tool: owners for tool, owners in tool_providers.items() if len(owners) > 1}
    if duplicate_tools:
        details = "; ".join(f"{tool} from {', '.join(owners)}" for tool, owners in sorted(duplicate_tools.items()))
        message = "duplicate tool registrations make composition order-dependent: " + details
        (errors if strict else warnings).append(message)

    for hook, owners in sorted(hook_providers.items()):
        if len(owners) > 1 and hook in {"pre_tool_call", "pre_llm_call", "transform_tool_result", "transform_llm_output", "tool_execution", "llm_execution"}:
            warnings.append(f"hook {hook} is provided by multiple plugins ({', '.join(owners)}); ordering and compounded rewrites need a trial")

    if len(memory_like) > 1:
        warnings.append("multiple memory-category plugins selected; Hermes memory providers/context engines are often single-select")

    if platform_sets:
        common = set.intersection(*(platforms for _, platforms in platform_sets)) if len(platform_sets) > 1 else platform_sets[0][1]
        if not common:
            names = ", ".join(f"{name}={sorted(platforms)}" for name, platforms in platform_sets)
            errors.append("selected plugins have no common declared platform: " + names)

    known_tools = set(tool_providers) | local_tool_names
    unknown_uses: dict[str, list[str]] = {}
    for step in normalized.get("workflow") or []:
        unknown = []
        for tool in step.get("uses") or []:
            if tool in known_tools or tool.startswith("mcp__"):
                continue
            unknown.append(tool)
        if unknown:
            unknown_uses[str(step.get("id"))] = unknown
    if unknown_uses:
        details = "; ".join(f"{step}: {', '.join(tools)}" for step, tools in sorted(unknown_uses.items()))
        warnings.append("workflow references tools not visible in the scan/catalog (dynamic MCP or plugin runtime tools may still exist): " + details)

    for step in normalized.get("workflow") or []:
        effects = set(step.get("side_effects") or [])
        if effects & {"write", "external_write"}:
            risk["external_write"] = True
        if "publish" in effects:
            risk["publish"] = True
        if "spend" in effects:
            risk["spend"] = True
        if "destructive" in effects:
            risk["destructive"] = True
        if "unknown" in effects:
            warnings.append(f"workflow step {step.get('id')}: side effects are unknown; refine before any live trial")

    capabilities_required = list(normalized.get("capabilities_required") or [])
    if capabilities_required:
        haystack = " ".join(
            str(selected.get("description") or "") + " " + str(selected.get("name") or "") + " " +
            " ".join(catalog_mod.entry_capability_list(selected, "provides_tools"))
            for selected in selected_entries.values()
        ).lower()
        missing_caps = []
        for capability in capabilities_required:
            tokens = catalog_mod.token_set(capability)
            if tokens and not any(token in haystack for token in tokens):
                missing_caps.append(capability)
        if missing_caps:
            warnings.append("capabilities not obviously covered by selected plugins: " + ", ".join(missing_caps))

    provenance = normalized.setdefault("provenance", {})
    if not isinstance(provenance, dict):
        provenance = {}
        normalized["provenance"] = provenance
    provenance.setdefault("generated_by", "hermes-alloy/0.1.0")
    provenance["recipe_hash"] = recipe_fingerprint(normalized)

    valid = not errors
    return {
        "valid": valid,
        "errors": errors,
        "warnings": warnings,
        "missing_plugins": sorted(missing),
        "unknown_tool_uses": unknown_uses,
        "summary": {
            "name": name,
            "plugins": len(plugins),
            "workflow_steps": len(workflow),
            "required_env": sorted(required_env),
            "capabilities_required": capabilities_required,
        },
        "risk": {key: bool(value) for key, value in sorted(risk.items()) if value},
        "recipe_hash": provenance["recipe_hash"],
        "normalized": normalized,
    }


def parse_recipe_payload(payload: Any) -> dict[str, Any]:
    if isinstance(payload, Mapping):
        return dict(payload)
    if not isinstance(payload, str) or not payload.strip():
        raise ValueError("recipe must be a mapping, JSON string, YAML string, or path")
    text = payload.strip()
    path = Path(text).expanduser()
    if path.is_file():
        text = path.read_text(encoding="utf-8")
    try:
        parsed = json.loads(text)
    except ValueError:
        parsed = safe_load(text)
    if not isinstance(parsed, dict):
        raise ValueError("recipe did not parse to a mapping")
    return parsed


def recipe_path(name: str) -> Path:
    safe = "".join(ch for ch in name if ch.isalnum() or ch in "-_")
    if not safe:
        raise ValueError("invalid recipe name")
    return store.recipes_dir() / f"{safe}.yaml"


def save_recipe(recipe: Mapping[str, Any], *, overwrite: bool = False) -> Path:
    normalized = normalize_recipe(recipe)
    secret_paths = _scan_secret_values(normalized)
    if secret_paths:
        raise ValueError("recipe contains secret-like value in " + ", ".join(secret_paths))
    validation_hash = recipe_fingerprint(normalized)
    provenance = normalized.setdefault("provenance", {})
    provenance["recipe_hash"] = validation_hash
    name = str((normalized.get("metadata") or {}).get("name") or "")
    path = recipe_path(name)
    if path.exists() and not overwrite:
        raise FileExistsError(f"Alloy recipe {name!r} already exists; choose a unique metadata.name or pass overwrite=true")
    store.atomic_write_text(path, safe_dump(normalized))
    store.atomic_write_json(path.with_suffix(".json"), normalized)
    return path


def load_recipe(name_or_path: str) -> dict[str, Any]:
    path = Path(name_or_path).expanduser()
    if not path.is_file():
        path = recipe_path(name_or_path)
    if not path.is_file() and path.with_suffix(".json").is_file():
        path = path.with_suffix(".json")
    if not path.is_file():
        raise FileNotFoundError(f"no Alloy recipe named {name_or_path!r}")
    return parse_recipe_payload(str(path))


def list_recipes() -> list[dict[str, Any]]:
    root = store.recipes_dir()
    if not root.is_dir():
        return []
    recipes = []
    for path in sorted(root.glob("*.yaml")):
        try:
            recipe = parse_recipe_payload(str(path))
            metadata = recipe.get("metadata") or {}
            provenance = recipe.get("provenance") or {}
            recipes.append({
                "name": metadata.get("name") or path.stem,
                "goal": metadata.get("goal") or "",
                "updated_at": path.stat().st_mtime,
                "path": str(path),
                "plugins": len(recipe.get("plugins") or []),
                "workflow_steps": len(recipe.get("workflow") or []),
                "recipe_hash": provenance.get("recipe_hash") or "",
            })
        except Exception as exc:
            recipes.append({"name": path.stem, "path": str(path), "error": str(exc)})
    return recipes
