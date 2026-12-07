# mcp/

Read-only MCP server for ArthaGraph data. The first transport is stdio.

## Ownership

`wt/mcp-server` owns `mcp/`. Do not edit web, pipeline, adapters, contracts, or root lockfiles.

## Data Access

- Serve prebuilt static JSON slices and Parquet metadata from `dist-data/` or bundled fixtures.
- No live database, no query server, no DuckDB daemon, and no upstream portal calls at tool runtime.
- If a deployment needs remote reads, use published static HTTPS artifacts with range requests. Do not add a database dependency.
- Load data lazily per tool call and keep memory bounded.
- Return the snapshot, license, and source URL with every data response.

## Server

- Implement stdio first. HTTP transport comes only after the stdio tool surface is stable.
- Reserve stdout for JSON-RPC. Send logs and diagnostics to stderr only.
- Never print banners, progress bars, or debug output to stdout.
- Handle SIGINT and SIGTERM by closing cleanly.
- Keep startup fast. Do not scan the entire dataset to answer a tool list request.

## Tools

- Tool names use snake_case with the `arthagraph_` prefix, for example `arthagraph_get_trade_flows` and `arthagraph_search_entities`.
- Every tool has a description that states what it returns, the snapshot it reads, and its license.
- Input schemas are explicit and validated. Reject unknown fields rather than ignoring them.
- Support pagination with a bounded page size. Never return an unbounded table.
- Output schemas are stable and typed. Do not return raw DuckDB rows with internal columns.
- Read-only means no tool mutates data, registry, or files.

## Errors

- Return structured errors: `code`, `message`, and an optional `details` object.
- Use stable codes such as `INVALID_INPUT`, `NOT_FOUND`, `DATA_UNAVAILABLE`, and `INTERNAL`.
- Never expose stack traces, filesystem paths, environment variables, or tokens.
- A missing slice is `DATA_UNAVAILABLE`, not an empty result.

## Testing

- Unit tests run against fixtures in `mcp/test/fixtures/` or `contracts/fixtures/`.
- No live portal calls and no network access in tests.
- Cover tool discovery, schema validation, pagination bounds, error codes, and license metadata.
- Snapshot-test the JSON-RPC responses where practical.

## Commands

```bash
pnpm install
pnpm --filter mcp build
pnpm --filter mcp test
pnpm exec biome check mcp
```

## Handoff

Report tools added or changed, input and output schemas, fixture coverage, and the stdio smoke test. Flag any tool that needs a pipeline slice instead of reading a file directly.
