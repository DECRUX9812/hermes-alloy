"""Profile-scoped storage for Alloy.

All paths are resolved lazily. Hermes can serve several profiles in one process,
so this module never caches HERMES_HOME at import time.
"""

from __future__ import annotations

import datetime as _datetime
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

PLUGIN_NAME = "alloy"


def hermes_home() -> Path:
    return Path(os.environ.get("HERMES_HOME", "~/.hermes")).expanduser()


def data_dir() -> Path:
    try:
        from plugins.plugin_storage import plugin_data_dir  # type: ignore

        return Path(plugin_data_dir(PLUGIN_NAME))
    except Exception:
        return hermes_home() / "plugin-data" / PLUGIN_NAME


def cache_dir() -> Path:
    return data_dir() / "cache"


def recipes_dir() -> Path:
    return data_dir() / "recipes"


def trials_dir() -> Path:
    return data_dir() / "trials"


def scans_dir() -> Path:
    return data_dir() / "scans"


def ensure(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def atomic_write_bytes(path: Path, payload: bytes) -> Path:
    ensure(path.parent)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return path


def atomic_write_text(path: Path, payload: str) -> Path:
    return atomic_write_bytes(path, payload.encode("utf-8"))


def jsonable(value: Any) -> Any:
    """Convert YAML/Python scalar types used in recipes into JSON-safe values."""
    if isinstance(value, dict):
        converted: dict[str, Any] = {}
        for key, child in value.items():
            text_key = str(key)
            if text_key in converted:
                raise ValueError(f"mapping keys collide when converted to JSON object keys: {text_key!r}")
            converted[text_key] = jsonable(child)
        return converted
    if isinstance(value, (list, tuple)):
        return [jsonable(child) for child in value]
    if isinstance(value, (_datetime.datetime, _datetime.date, _datetime.time)):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    return value


def atomic_write_json(path: Path, payload: Any) -> Path:
    return atomic_write_text(path, json.dumps(jsonable(payload), ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def utc_stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S", time.gmtime())
