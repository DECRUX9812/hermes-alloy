"""Operator CLI and slash-command helpers for Alloy."""

from __future__ import annotations

import json
import shlex
from typing import Any

from .tools import make_handler


def _print_json(raw: str) -> None:
    try:
        payload = json.loads(raw)
    except ValueError:
        print(raw)
        return
    print(json.dumps(payload, indent=2, ensure_ascii=False))


def setup_argparse(subparser) -> None:
    subs = subparser.add_subparsers(dest="alloy_command")
    scan = subs.add_parser("scan", help="Passive local capability scan")
    scan.add_argument("--json", action="store_true")
    search = subs.add_parser("search", help="Search the plugin catalog by intent")
    search.add_argument("intent", nargs="+")
    search.add_argument("--limit", type=int, default=8)
    search.add_argument("--refresh", action="store_true")
    compose = subs.add_parser("compose", help="Compose and validate a recipe")
    compose.add_argument("goal", nargs="+")
    compose.add_argument("--plugin", action="append", default=[], dest="plugins")
    compose.add_argument("--auto", action="store_true", dest="auto_select")
    compose.add_argument("--save", action="store_true")
    validate = subs.add_parser("validate", help="Validate a recipe name or file")
    validate.add_argument("recipe")
    validate.add_argument("--strict", action="store_true")
    trial_cmd = subs.add_parser("trial", help="Write or run an isolated no-enable install trial")
    trial_cmd.add_argument("recipe")
    trial_cmd.add_argument("--install", action="store_true")
    trial_cmd.add_argument("--confirm", action="store_true")
    trial_cmd.add_argument("--allow-deps", action="store_true")
    subs.add_parser("list", help="List saved recipes")
    show = subs.add_parser("show", help="Show one saved recipe")
    show.add_argument("name")
    subparser.set_defaults(func=handle_cli)


def handle_cli(args, ctx=None) -> int:
    handler = make_handler(ctx)
    command = getattr(args, "alloy_command", None)
    if command == "scan":
        raw = handler({"action": "scan"})
    elif command == "search":
        raw = handler({"action": "search", "intent": " ".join(args.intent), "limit": args.limit, "refresh": args.refresh})
    elif command == "compose":
        raw = handler({
            "action": "compose", "goal": " ".join(args.goal), "plugins": args.plugins,
            "auto_select": args.auto_select, "save": args.save,
        })
    elif command == "validate":
        raw = handler({"action": "validate", "recipe": args.recipe, "strict": args.strict})
    elif command == "trial":
        raw = handler({
            "action": "trial", "name": args.recipe, "install": args.install,
            "confirm": args.confirm, "allow_deps": args.allow_deps,
        })
    elif command == "list":
        raw = handler({"action": "list"})
    elif command == "show":
        raw = handler({"action": "show", "name": args.name})
    else:
        print("Usage: hermes alloy <scan|search|compose|validate|trial|list|show>")
        return 2
    _print_json(raw)
    try:
        return 0 if json.loads(raw).get("ok") else 1
    except ValueError:
        return 0


def handle_slash(raw_args: str, ctx=None) -> str:
    """Compact /alloy command for in-session operator checks."""
    handler = make_handler(ctx)
    parts = shlex.split(raw_args or "")
    if not parts or parts[0] in {"help", "-h", "--help"}:
        return (
            "Alloy: /alloy scan · /alloy search <need> · /alloy compose <goal> -- <plugin>[,<plugin>] · "
            "/alloy validate <recipe> · /alloy list · /alloy trial <recipe>"
        )
    command = parts[0]
    if command == "scan":
        return handler({"action": "scan", "sample_limit": 8})
    if command == "search" and len(parts) > 1:
        return handler({"action": "search", "intent": " ".join(parts[1:]), "limit": 5})
    if command == "compose" and len(parts) > 1:
        if "--" in parts:
            cut = parts.index("--")
            goal = " ".join(parts[1:cut])
            plugins = [item for piece in parts[cut + 1:] for item in piece.split(",") if item]
        else:
            goal = " ".join(parts[1:])
            plugins = []
        return handler({"action": "compose", "goal": goal, "plugins": plugins, "auto_select": not plugins})
    if command == "validate" and len(parts) > 1:
        return handler({"action": "validate", "recipe": parts[1]})
    if command == "list":
        return handler({"action": "list"})
    if command == "trial" and len(parts) > 1:
        return handler({"action": "trial", "name": parts[1], "mode": "plan"})
    return "Unknown /alloy command. Try /alloy help"
