"""Setuptools entry-point adapter for Alloy."""

from __future__ import annotations

from typing import Any

from .cli import handle_cli, handle_slash, setup_argparse
from .tools import SCHEMA, TOOL_NAME, make_handler


def register(ctx: Any) -> None:
    ctx.register_tool(name=TOOL_NAME, toolset="alloy", schema=SCHEMA, handler=make_handler(ctx))
    ctx.register_command(
        "alloy",
        handler=lambda raw_args="": handle_slash(raw_args, ctx=ctx),
        description="Compose and validate mission-specific plugin stacks",
        args_hint="[scan|search|compose|validate|trial|list]",
    )
    ctx.register_cli_command(
        name="alloy",
        help="Compose mission-specific plugin stacks",
        setup_fn=setup_argparse,
        handler_fn=lambda args: handle_cli(args, ctx=ctx),
    )
