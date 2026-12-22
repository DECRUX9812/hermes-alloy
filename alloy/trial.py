"""Disposable-home recipe trials.

The default trial is a written plan only. Install trials are deliberately narrow:
they install catalog entries with --no-enable into an empty HERMES_HOME, using a
scrubbed environment. They never enable plugins, never run the mission, and never
copy credentials.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Mapping

from . import store
from .recipes import normalize_recipe
from .yamlutil import safe_dump

_ENV_ALLOWLIST = ("PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LC_ALL", "TMPDIR")
_SAFE_TRIAL_NAME = re.compile(r"[^A-Za-z0-9_-]+")


def _trial_root(name: str) -> tuple[Path, Path]:
    safe_name = _SAFE_TRIAL_NAME.sub("-", name).strip("-._") or "mission"
    trial_id = f"{store.utc_stamp()}-{safe_name[:80]}"
    base = store.trials_dir().resolve()
    root = (base / trial_id).resolve()
    if root.parent != base:
        raise ValueError("unsafe trial name")
    return root, root / "HERMES_HOME"


def scrubbed_env(trial_home: Path) -> dict[str, str]:
    env = {key: os.environ[key] for key in _ENV_ALLOWLIST if os.environ.get(key)}
    env["HERMES_HOME"] = str(trial_home)
    env.pop("HERMES_PROFILE", None)
    return env


def hermes_executable() -> str | None:
    return shutil.which("hermes")


def prepare_trial(recipe: Mapping[str, Any], *, execute: bool = False, confirm: bool = False,
                  allow_deps: bool = False, timeout_seconds: int = 240) -> dict[str, Any]:
    normalized = normalize_recipe(recipe)
    name = str((normalized.get("metadata") or {}).get("name") or "mission")
    root, home_path = _trial_root(name)
    root = store.ensure(root)
    home = store.ensure(home_path)
    store.atomic_write_text(root / "recipe.yaml", safe_dump(normalized))

    commands = []
    for plugin in normalized.get("plugins") or []:
        plugin_name = str(plugin.get("name") or "")
        if not plugin_name:
            continue
        cmd = ["hermes", "plugins", "install", plugin_name]
        sha = str(plugin.get("sha") or "").strip()
        if sha:
            cmd.extend(["--ref", sha])
        cmd.append("--no-enable")
        if allow_deps:
            cmd.append("--yes-deps")
        else:
            cmd.append("--no-deps")
        commands.append(cmd)

    commands_text = "\n".join(" ".join(cmd) for cmd in commands) or "# no plugins in recipe"
    store.atomic_write_text(root / "install-commands.txt", commands_text + "\n")
    receipt: dict[str, Any] = {
        "ok": True,
        "mode": "install" if execute else "plan",
        "trial_dir": str(root),
        "hermes_home": str(home),
        "commands": commands,
        "executed": False,
        "steps": [],
        "warnings": [],
    }

    if not execute:
        receipt["warnings"].append("plan-only trial: nothing was installed or executed")
        store.atomic_write_json(root / "receipt.json", receipt)
        return receipt
    if not confirm:
        receipt["ok"] = False
        receipt["error"] = "install trials require confirm=true"
        store.atomic_write_json(root / "receipt.json", receipt)
        return receipt
    local_plugins = [
        str(plugin.get("name") or "")
        for plugin in normalized.get("plugins") or []
        if str(plugin.get("source") or "") == "local"
    ]
    if local_plugins:
        receipt["ok"] = False
        receipt["error"] = "install trials require catalog plugins with reviewed pins: " + ", ".join(local_plugins)
        store.atomic_write_json(root / "receipt.json", receipt)
        return receipt
    exe = hermes_executable()
    if not exe:
        receipt["ok"] = False
        receipt["error"] = "hermes executable not found on PATH"
        store.atomic_write_json(root / "receipt.json", receipt)
        return receipt

    env = scrubbed_env(home)
    receipt["executed"] = True
    for cmd in commands:
        real_cmd = [exe] + cmd[1:]
        started = time.time()
        try:
            proc = subprocess.run(
                real_cmd,
                env=env,
                text=True,
                capture_output=True,
                timeout=max(10, min(int(timeout_seconds or 240), 900)),
                cwd=str(root),
                shell=False,
            )
            result = {
                "command": real_cmd,
                "exit_code": proc.returncode,
                "duration_seconds": round(time.time() - started, 2),
                "stdout_tail": (proc.stdout or "")[-4000:],
                "stderr_tail": (proc.stderr or "")[-4000:],
            }
        except subprocess.TimeoutExpired as exc:
            result = {
                "command": real_cmd,
                "exit_code": None,
                "duration_seconds": round(time.time() - started, 2),
                "error": f"timeout after {exc.timeout}s",
                "stdout_tail": (exc.stdout or "")[-4000:] if isinstance(exc.stdout, str) else "",
                "stderr_tail": (exc.stderr or "")[-4000:] if isinstance(exc.stderr, str) else "",
            }
        receipt["steps"].append(result)
        log_name = f"install-{len(receipt['steps']):02d}.json"
        store.atomic_write_json(root / log_name, result)
        if result.get("exit_code") != 0:
            receipt["ok"] = False
            receipt["error"] = "an install command failed; see step receipts"
            break

    store.atomic_write_json(root / "receipt.json", receipt)
    return receipt
