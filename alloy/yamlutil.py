"""Small YAML compatibility layer.

Hermes installations normally have a YAML implementation already; PyYAML is the
only declared Alloy dependency for standalone use.
"""

from __future__ import annotations

from typing import Any


def safe_load(text: str) -> Any:
    try:
        import yaml  # type: ignore

        return yaml.safe_load(text)
    except ImportError:
        try:
            from ruamel.yaml import YAML  # type: ignore

            return YAML(typ="safe").load(text)
        except ImportError as exc:
            raise RuntimeError("YAML support requires pyyaml or ruamel.yaml") from exc


def safe_dump(payload: Any) -> str:
    try:
        import yaml  # type: ignore

        return yaml.safe_dump(payload, sort_keys=False, allow_unicode=True)
    except ImportError:
        try:
            from ruamel.yaml import YAML  # type: ignore
            from io import StringIO

            out = StringIO()
            YAML(typ="safe").dump(payload, out)
            return out.getvalue()
        except ImportError as exc:
            raise RuntimeError("YAML support requires pyyaml or ruamel.yaml") from exc
