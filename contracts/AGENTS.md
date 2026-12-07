# contracts/

Status: FROZEN in Step 0. Treat this directory as read-only unless the Step 0 owner explicitly instructs otherwise.

## Ownership

This directory holds the shared contract surface for every language and worktree:

- `contracts/python/arthagraph_contracts/`: Pydantic v2 models, enums, validators.
- `contracts/jsonschema/`: generated JSON Schema. Never hand-edit.
- `contracts/ts/src/types.ts`: hand-maintained TypeScript mirror, checked against fixtures.
- `contracts/fixtures/`: generated golden fixtures used by adapters, pipeline, web, OG, and MCP tests. Never hand-edit.
- `contracts/scripts/`: schema export and fixture generation only.
- `contracts/python/tests/`: contract validation and round-trip tests.

Pydantic models are the single source of truth. JSON Schema and fixtures are derived artifacts.

## Allowed Edits

- Read anything in this directory.
- Edit `contracts/python/arthagraph_contracts/` only with explicit approval from the Step 0 owner.
- Edit `contracts/scripts/` only when the change is part of an approved contract change.
- Add tests under `contracts/python/tests/` when they describe existing behavior.

Do not edit generated files directly. Do not change field names, types, enums, required sets, or license tags as a side effect of another task. Do not edit root lockfiles from this worktree.

## Regeneration

Run these after any approved model change, in this order:

```bash
uv run python contracts/scripts/export_schemas.py
uv run python contracts/scripts/generate_golden_fixtures.py
uv run pytest contracts/python/tests
uv run ruff check contracts/python
uv run ty check
```

`export_schemas.py` is the only way to produce JSON Schema. `generate_golden_fixtures.py` is the only way to produce fixture JSON. Commit the model change, regenerated schemas, regenerated fixtures, and TypeScript mirror in one change.

## Cross-Language Sync

- JSON uses snake_case field names exactly as exported. TypeScript types must mirror the JSON Schema without widening, renaming, or making required fields optional.
- The TypeScript mirror must typecheck against `contracts/fixtures/` in the same change that alters a schema.
- Adapters, pipeline, web, OG, and MCP consume only exported contracts. No private copies of shared shapes.
- A fixture is valid only when it validates against its JSON Schema and its Pydantic model.
- If a consumer needs a new field, change the model first, regenerate, then update each consumer.

## Determinism

Fixtures use fixed snapshot dates, fixed seeds, and stable key ordering. No `datetime.now()`, random UUIDs, or machine-specific paths inside fixture values. Two runs on two machines must produce identical bytes and identical `sha256` hashes.

## Handoff

Report the approved change, the schema files regenerated, the fixture hashes, the TypeScript mirror updated, and the commands run. If any consumer cannot be updated in the same change, stop and report the conflict instead of shipping a partial contract.
