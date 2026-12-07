import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { ArthagraphError } from "../src/errors.js";
import { DataClient, DEFAULT_DATA_URL, normalizeDataUrl, readServerConfig } from "../src/index.js";
import { createFixtureFetch, TEST_DATA_URL } from "./helpers.js";

const manifestPath = "releases/latest.json";

test("caches a slice in memory and reuses the disk cache across clients", async () => {
  const cacheDir = await mkdtemp(join(tmpdir(), "arthagraph-mcp-cache-"));
  try {
    const firstFetch = createFixtureFetch();
    const first = new DataClient({
      baseUrl: TEST_DATA_URL,
      cacheDir,
      cacheTtlMs: 60_000,
      fetchImpl: firstFetch,
      now: () => 1_000,
    });
    const manifest = await first.getManifest();
    const again = await first.getManifest();
    assert.equal(firstFetch.calls.length, 1);
    assert.equal(manifest.release_id, again.release_id);

    const secondFetch = createFixtureFetch();
    const second = new DataClient({
      baseUrl: TEST_DATA_URL,
      cacheDir,
      cacheTtlMs: 60_000,
      fetchImpl: secondFetch,
      now: () => 2_000,
    });
    await second.getManifest();
    assert.equal(secondFetch.calls.length, 0);
  } finally {
    await rm(cacheDir, { recursive: true, force: true });
  }
});

test("refetches after the cache TTL expires", async () => {
  const cacheDir = await mkdtemp(join(tmpdir(), "arthagraph-mcp-cache-"));
  try {
    let now = 0;
    const fetchImpl = createFixtureFetch();
    const client = new DataClient({
      baseUrl: TEST_DATA_URL,
      cacheDir,
      cacheTtlMs: 1_000,
      fetchImpl,
      now: () => now,
    });
    await client.getJson(manifestPath);
    now = 500;
    await client.getJson(manifestPath);
    assert.equal(fetchImpl.calls.length, 1);
    now = 2_000;
    await client.getJson(manifestPath);
    assert.equal(fetchImpl.calls.length, 2);
  } finally {
    await rm(cacheDir, { recursive: true, force: true });
  }
});

test("maps HTTP and network failures to structured errors", async () => {
  const fake = (status: number, body: string, contentType = "application/json") =>
    new DataClient({
      baseUrl: TEST_DATA_URL,
      cacheDir: null,
      fetchImpl: async () =>
        new Response(body, { status, headers: { "content-type": contentType } }),
    });

  await assert.rejects(fake(404, "{}").getJson(manifestPath), isCode("NOT_FOUND"));
  await assert.rejects(fake(503, "{}").getJson(manifestPath), isCode("DATA_UNAVAILABLE"));
  await assert.rejects(
    fake(200, "not-json", "text/plain").getJson(manifestPath),
    isCode("DATA_UNAVAILABLE"),
  );
  await assert.rejects(
    new DataClient({
      baseUrl: TEST_DATA_URL,
      cacheDir: null,
      fetchImpl: async () => {
        throw new Error("socket hang up");
      },
    }).getJson(manifestPath),
    isCode("DATA_UNAVAILABLE"),
  );
  await assert.rejects(fake(200, "{}").getManifest(), isCode("DATA_UNAVAILABLE"));
});

test("rejects traversal paths before building a URL", async () => {
  const client = new DataClient({ baseUrl: TEST_DATA_URL, cacheDir: null });
  await assert.rejects(client.getJson("../../etc/passwd"), isCode("INVALID_INPUT"));
});

test("validates ARTHAGRAPH_DATA_URL and parses cache settings", () => {
  assert.equal(normalizeDataUrl("https://example.test/v1/"), "https://example.test/v1");
  assert.throws(() => normalizeDataUrl("ftp://example.test/v1"));
  assert.throws(() => normalizeDataUrl("not a url"));
  assert.throws(() => normalizeDataUrl("https://example.test/v1?token=secret"));

  const defaults = readServerConfig({});
  assert.equal(defaults.dataUrl, DEFAULT_DATA_URL);
  assert.ok(defaults.cacheDir?.endsWith("arthagraph-mcp-cache"));

  const custom = readServerConfig({
    ARTHAGRAPH_DATA_URL: "http://localhost:8787/v1",
    ARTHAGRAPH_CACHE_DIR: "off",
    ARTHAGRAPH_CACHE_TTL_SECONDS: "120",
    ARTHAGRAPH_REQUEST_TIMEOUT_SECONDS: "3",
  });
  assert.equal(custom.dataUrl, "http://localhost:8787/v1");
  assert.equal(custom.cacheDir, null);
  assert.equal(custom.cacheTtlMs, 120_000);
  assert.equal(custom.requestTimeoutMs, 3_000);
});

function isCode(code: string): (error: unknown) => boolean {
  return (error: unknown) => error instanceof ArthagraphError && error.code === code;
}
