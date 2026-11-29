# Alloy — mission-specific plugin composition for Hermes

Hermes has thousands of plugins. The hard problem is no longer finding one integration; it is safely combining the right few for one mission without permanently installing a pile of overlapping capabilities.

**Alloy is a mission-specific plugin composer.** It scans the capabilities already available, searches the reviewed Hermes plugin catalog, helps the agent design the smallest useful multi-plugin stack, validates that stack as a pinned declarative recipe, and can prove catalog installability inside a disposable `HERMES_HOME` with every plugin left disabled.

It is the composition layer, not another dashboard, memory provider, connector, or single-purpose integration.

## What an Alloy recipe is

An Alloy recipe is a versioned `MissionStack` document:

```yaml
apiVersion: alloy/v1
kind: MissionStack
metadata:
  name: release-readiness
  goal: Prepare this repository for release
plugins:
  - name: some-catalog-plugin
    repo: https://github.com/owner/repo
    sha: 0123456789abcdef0123456789abcdef01234567
    role: Why this plugin is in the stack
    required: true
workflow:
  - id: assess
    title: Inspect current state
    uses: []
    side_effects: [read]
    approval: normal
  - id: execute
    title: Run the release preparation flow
    uses: [some_tool]
    side_effects: [unknown]
    approval: required
cleanup:
  mode: ephemeral
```

Recipes pin catalog plugins to exact reviewed SHAs, name required environment variables without storing secrets, declare workflow side effects, and carry a content hash so later review/diffing is meaningful.

## Safety model

Alloy is intentionally conservative:

- composing, validating, saving, and exporting recipes are local operations;
- `trial` defaults to a **plan-only** disposable-home receipt;
- an install trial requires `confirm=true`, uses a scrubbed environment, runs `hermes plugins install <name> --no-enable`, and stops on failure;
- install trials never copy credentials, never enable plugins, and never run the mission;
- recipes containing secret-looking values fail validation;
- Alloy never dispatches other tools internally, so it cannot bypass Hermes approvals, hooks, or middleware.

Network access happens only when the catalog is fetched or when an explicitly confirmed install trial asks Hermes to install catalog entries.

## Why this is different

Adjacent catalog plugins solve pieces of the problem:

- `plugin-scout` recommends and warns, but does not compose or test a stack;
- `test-drive` tries one plugin in a temporary home, not a multi-plugin mission harness;
- `proving-ground` tests an existing plugin stack, but does not design one;
- `mandate` learns least privilege for cron jobs;
- `codemode`, `kata`, `physis`, and `mulligan` cover orchestration/replay niches, not catalog-aware multi-plugin composition.

Alloy fills the missing layer between them: declarative, reviewable, least-necessary plugin composition.

## Install

From a checkout:

```bash
git clone https://github.com/DECRUX9812/hermes-alloy
hermes plugins install --path ./hermes-alloy
hermes plugins enable alloy
```

When submitted to the catalog, installation will be:

```bash
hermes plugins install alloy
hermes plugins enable alloy
```

## Agent workflow

The bundled skill is available as `alloy:alloy-mission-composition` after enablement. The intended flow is:

1. `alloy scan` — passive local capability inventory.
2. `alloy search` — rank catalog candidates for the mission need.
3. `alloy compose` — build a pinned recipe from explicitly selected plugins.
4. `alloy validate` — check pins, secret leakage, duplicate tools, hook interactions, platform overlap, missing env vars, and risk labels.
5. `alloy save` / `list` / `show` / `export` — manage reusable recipes.
6. `alloy trial` — write a disposable install plan; only with explicit confirmation, execute no-enable installs in an isolated home.

Example tool call:

```json
{
  "action": "compose",
  "goal": "Prepare this repository for release",
  "plugins": ["plugin-scout", "proving-ground"],
  "capabilities_required": ["plugin compatibility assessment"],
  "workflow": [
    {"id": "assess", "title": "Inspect installed plugins", "uses": [], "side_effects": ["read"], "approval": "normal"},
    {"id": "verify", "title": "Run compatibility probes", "uses": [], "side_effects": ["read"], "approval": "required"}
  ],
  "save": true
}
```

## Operator commands

Slash command:

```text
/alloy help
/alloy scan
/alloy search plugin compatibility testing
/alloy compose prepare release -- proving-ground,plugin-scout
/alloy validate release-readiness
/alloy list
```

Terminal command when Hermes exposes plugin CLI registration:

```bash
hermes alloy scan
hermes alloy search plugin compatibility testing
hermes alloy validate path/to/recipe.yaml --strict
hermes alloy trial release-readiness
```

## Development

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest
hermes plugins validate .
```

The implementation is deliberately small and auditable: stdlib-first, PyYAML only, no background process, no hidden model calls, no self-updater.

## License

MIT © Ritesh Patel / DECRUX9812
