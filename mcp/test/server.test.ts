import assert from "node:assert/strict";
import { after, before, describe, it } from "node:test";

import {
  callTool,
  fixtureReleaseId,
  readEnvelope,
  readError,
  startServer,
  type TestHarness,
  textContent,
} from "./helpers.js";

const TOOL_NAMES = [
  "get_entity_telemetry",
  "get_latest_divergences",
  "get_sector_flows",
  "get_trade_hsn",
  "search_indian_economy",
];

describe("MCP server surface", () => {
  let harness: TestHarness;

  before(async () => {
    harness = await startServer();
  });

  after(async () => {
    await harness.client.close();
    await harness.server.close();
  });

  it("lists exactly the five read-only ArthaGraph tools", async () => {
    const { tools } = await harness.client.listTools();
    assert.deepEqual(tools.map((tool) => tool.name).sort(), TOOL_NAMES);
    assert.equal(tools.length, 5);
    for (const tool of tools) {
      assert.equal(tool.annotations?.readOnlyHint, true);
      assert.equal(tool.annotations?.destructiveHint, false);
      assert.match(tool.description ?? "", /Snapshot:/);
      assert.match(tool.description ?? "", /License:/);
      assert.match(tool.description ?? "", /ARTHAGRAPH_DATA_URL/);
    }
  });

  it("rejects unknown input fields instead of ignoring them", async () => {
    const result = await callTool(harness.client, "search_indian_economy", {
      query: "chemicals",
      unexpected: true,
    });
    assert.equal(result.isError, true);
    assert.match(textContent(result), /Input validation error|Unrecognized key/i);
  });

  it("rejects a page size above the published bound", async () => {
    const result = await callTool(harness.client, "search_indian_economy", {
      query: "hsn",
      limit: 26,
    });
    assert.equal(result.isError, true);
    assert.match(textContent(result), /Input validation error/i);
  });

  it("returns snapshot and license metadata with every successful response", async () => {
    const result = await callTool(harness.client, "search_indian_economy", { query: "chemicals" });
    const envelope = readEnvelope(result);
    assert.deepEqual(Object.keys(envelope).sort(), ["data", "license", "snapshot", "source_url"]);
    assert.equal(envelope.snapshot.release_id, fixtureReleaseId());
    assert.equal(envelope.snapshot.snapshot_date, "2026-11-30");
    assert.equal(envelope.snapshot.data_url, "https://data.test/v1");
    assert.equal(envelope.source_url, "https://data.test/v1/search-index.json");
    assert.ok(envelope.license.includes("GODL-India"));
    assert.ok(envelope.license.includes("Upstream-Attributed-NonCommercial-Research"));
  });

  it("enforces bounded page sizes", async () => {
    const result = await callTool(harness.client, "search_indian_economy", {
      query: "hsn",
      limit: 26,
    });
    assert.equal(result.isError, true);
    assert.match(textContent(result), /Input validation error/i);
  });

  it("returns a structured NOT_FOUND when a slice is missing", async () => {
    const result = await callTool(harness.client, "get_sector_flows", {
      sector_slug: "not-a-real-sector",
    });
    const error = readError(result);
    assert.equal(error.code, "NOT_FOUND");
    assert.equal(error.details?.sector_slug, "not-a-real-sector");
  });
});
