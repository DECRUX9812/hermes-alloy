"""Hermes plugin entry point for Alloy."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

_PLUGIN_DIR = str(Path(__file__).resolve().parent)
if _PLUGIN_DIR not in sys.path:
    sys.path.insert(0, _PLUGIN_DIR)

try:
    from .alloy.cli import handle_slash, setup_argparse, handle_cli  # type: ignore
    from .alloy.tools import SCHEMA, TOOL_NAME, make_handler  # type: ignore
except ImportError:
    from alloy.cli import handle_slash, setup_argparse, handle_cli  # type: ignore
    from alloy.tools import SCHEMA, TOOL_NAME, make_handler  # type: ignore


def register(ctx: Any) -> None:
    """Register Alloy. Registration is intentionally side-effect free."""
    ctx.register_tool(name=TOOL_NAME, toolset="alloy", schema=SCHEMA, handler=make_handler(ctx))
    ctx.register_command(
        "alloy",
        handler=lambda raw_args="": handle_slash(raw_args, ctx=ctx),
        description="Compose and validate mission-specific plugin stacks",
        args_hint="[scan|search|compose|validate|trial|list]",
    )
    try:
        ctx.register_cli_command(
            name="alloy",
            help="Compose mission-specific plugin stacks",
            setup_fn=setup_argparse,
            handler_fn=lambda args: handle_cli(args, ctx=ctx),
        )
    except Exception:
        pass
    skills_dir = Path(__file__).resolve().parent / "skills"
    if skills_dir.is_dir():
        for child in sorted(skills_dir.iterdir()):
            skill_md = child / "SKILL.md"
            if child.is_dir() and skill_md.is_file():
                try:
                    ctx.register_skill(child.name, skill_md)
                except Exception:
                    pass
