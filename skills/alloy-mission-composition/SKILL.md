---
name: alloy-mission-composition
description: Compose a mission-specific Hermes plugin stack as a pinned Alloy recipe, validate it, and prove it only in a disposable no-enable home.
---

# Alloy mission composition

Use this skill when the user asks for a mission that may require several Hermes plugins, or asks what combination of plugins could accomplish a goal.

## Non-negotiable safety rules

1. Never install, enable, or permanently reconfigure plugins merely because Alloy produced a recipe.
2. Never put secrets, tokens, passwords, private keys, or credential values in a recipe. Required environment variable names belong in validation output only.
3. Never present `auto_select` output as final. It is a candidate shortlist; inspect descriptions, trust tier, required env vars, hooks, disclosures, and overlapping capabilities before selecting.
4. Do not use `trial` install mode unless the user explicitly approved an isolated no-enable install trial. Default to `mode: plan`.
5. Alloy does not execute mission tools. The agent must execute real work normally so Hermes approvals, hooks, middleware, and user visibility remain intact.

## Workflow

1. **Scan locally** with the `alloy` tool:
   `{"action":"scan"}`
   Treat this as passive evidence. Tool availability probes are not run.

2. **Search the catalog** for the mission need:
   `{"action":"search","intent":"<concrete need>","limit":8}`
   Prefer plugins whose descriptions match the mission rather than merely matching keywords. Watch for cost, public posting, destructive behavior, hosted MCP runtime drift, and credential requirements.

3. **Select the smallest stack yourself.** Usually one to four plugins is enough. Prefer complementary plugins over overlapping plugins. Do not include a plugin only because it is popular or official.

4. **Compose explicitly** with chosen catalog names and a meaningful workflow:
   `{"action":"compose","goal":"...","plugins":["name-a","name-b"],"capabilities_required":["..."],"workflow":[...],"save":false}`
   Every workflow step should name its tools in `uses` when known, declare `side_effects` honestly, and use `approval:"required"` for uncertain external writes, spends, publication, deployment, deletion, or irreversible effects.

5. **Review validation before saving.** Errors must be fixed. Warnings need judgment:
   - duplicate tool registrations mean order-dependent behavior;
   - multiple hooks can compound rewrites or approvals;
   - memory-category plugins can be single-select;
   - unknown workflow tools may be dynamic MCP tools, but may also be hallucinated;
   - remote-unpinned means a hosted server can change behavior outside the reviewed SHA.

6. **Save only valid recipes**:
   `{"action":"save","recipe":<recipe>}` or compose with `save:true` after validation is clean enough for the user's risk tolerance.

7. **Trial conservatively**:
   - default: `{"action":"trial","name":"<recipe>","mode":"plan"}`
   - only after explicit user approval: `{"action":"trial","name":"<recipe>","mode":"install","confirm":true}`
   Tell the user that install trials test installability only; they do not enable plugins, provide credentials, or prove mission success.

## Recipe quality bar

A good Alloy recipe is small, pinned, explainable, and reviewable:

- exact 40-character SHAs for catalog plugins;
- one sentence `role` per plugin;
- no duplicate tools unless the conflict is deliberate and documented;
- no secret values anywhere;
- concrete workflow steps rather than generic filler;
- explicit `unmet_requirements` when no plugin covers part of the mission;
- cleanup mode `ephemeral` unless the user deliberately chooses to keep the stack.

If the mission cannot be represented safely, stop and explain the missing capability instead of forcing a recipe.
