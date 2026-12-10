import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { ArthagraphError } from "../src/errors.js";
import { DataClient, DEFAULT_DATA_URL, normalizeDataUrl, readServerConfig } from "../src/index.js";
import { createFixtureFetch, fixtureApiRoot, repoRoot, TEST_DATA_URL } from "./helpers.js";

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

test("the default data URL follows the production platform manifest", () => {
  const platform = JSON.parse(
    readFileSync(join(repoRoot(), "config", "platform.json"), "utf8"),
  ) as {
    paths: { api: string };
    environments: { production: { r2_base_url: string } };
  };
  assert.equal(
    DEFAULT_DATA_URL,
    `${platform.environments.production.r2_base_url}${platform.paths.api}`,
  );
});

test("default URL and fetched paths match the pipeline /api/v1 release layout", async () => {
  interface ManifestFile {
    path: string;
  }
  interface Manifest {
    api_base_path: string;
    files: ManifestFile[];
  }

  const manifest = JSON.parse(
    readFileSync(join(fixtureApiRoot(), "releases", "latest.json"), "utf8"),
  ) as Manifest;
  assert.equal(manifest.api_base_path, "/api/v1");
  assert.equal(new URL(DEFAULT_DATA_URL).pathname, manifest.api_base_path);
  assert.ok(DEFAULT_DATA_URL.endsWith("/api/v1"));
  assert.ok(manifest.files.length > 0);
  assert.ok(
    manifest.files.every((file) =>
      /^(divergence|entities|hsn|sectors)\/[^/]+\.json$|^search-index\.json$/.test(file.path),
    ),
  );

  const requested: string[] = [];
  const client = new DataClient({
    baseUrl: DEFAULT_DATA_URL,
    cacheDir: null,
    fetchImpl: async (input) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
      requested.push(url);
      return new Response("{}", {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    },
  });

  for (const file of manifest.files) {
    await client.getJson(file.path);
    const url = requested.at(-1);
    assert.ok(url !== undefined);
    assert.equal(new URL(url).pathname, `${manifest.api_base_path}/${file.path}`);
    assert.ok(!url.includes("/api/v1/api/v1"));
  }
  assert.equal(
    new URL(client.sourceUrl("releases/latest.json")).pathname,
    "/api/v1/releases/latest.json",
  );
  assert.equal(
    new URL(client.sourceUrl("search-index.json")).pathname,
    "/api/v1/search-index.json",
  );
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

test("revalidates expired slices with If-None-Match and reuses a 304", async () => {
  let now = 0;
  const requests: Headers[] = [];
  const client = new DataClient({
    baseUrl: TEST_DATA_URL,
    cacheDir: null,
    cacheTtlMs: 1_000,
    now: () => now,
    fetchImpl: async (_input, init) => {
      requests.push(new Headers(init?.headers));
      if (requests.length === 1) {
        return new Response(JSON.stringify({ ok: true }), {
          status: 200,
          headers: { "content-type": "application/json", etag: '"slice-v1"' },
        });
      }
      return new Response(null, { status: 304, headers: { etag: '"slice-v1"' } });
    },
  });

  assert.deepEqual(await client.getJson("sectors/chemicals.json"), { ok: true });
  now = 5_000;
  assert.deepEqual(await client.getJson("sectors/chemicals.json"), { ok: true });

  assert.equal(requests.length, 2);
  assert.equal(requests[0]?.get("if-none-match"), null);
  assert.equal(requests[1]?.get("if-none-match"), '"slice-v1"');
});

test("does not cache a malformed 200 body", async () => {
  let calls = 0;
  const client = new DataClient({
    baseUrl: TEST_DATA_URL,
    cacheDir: null,
    cacheTtlMs: 60_000,
    fetchImpl: async () => {
      calls += 1;
      return new Response("{}", {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    },
  });

  await assert.rejects(client.getManifest(), isCode("DATA_UNAVAILABLE"));
  await assert.rejects(client.getManifest(), isCode("DATA_UNAVAILABLE"));
  assert.equal(calls, 2, "malformed manifests must be validated before caching");
});

test("does not cache 404 responses or a 304 without a cached body", async () => {
  let notFoundCalls = 0;
  const notFoundClient = new DataClient({
    baseUrl: TEST_DATA_URL,
    cacheDir: null,
    fetchImpl: async () => {
      notFoundCalls += 1;
      return new Response("{}", { status: 404 });
    },
  });
  await assert.rejects(notFoundClient.getJson(manifestPath), isCode("NOT_FOUND"));
  await assert.rejects(notFoundClient.getJson(manifestPath), isCode("NOT_FOUND"));
  assert.equal(notFoundCalls, 2);

  const bareClient = new DataClient({
    baseUrl: TEST_DATA_URL,
    cacheDir: null,
    fetchImpl: async () => new Response(null, { status: 304 }),
  });
  await assert.rejects(bareClient.getJson(manifestPath), isCode("DATA_UNAVAILABLE"));
});

test("revalidates an expired disk entry and refreshes its TTL", async () => {
  const cacheDir = await mkdtemp(join(tmpdir(), "arthagraph-mcp-cache-"));
  try {
    let now = 0;
    const first = new DataClient({
      baseUrl: TEST_DATA_URL,
      cacheDir,
      cacheTtlMs: 1_000,
      now: () => now,
      fetchImpl: async () =>
        new Response(JSON.stringify({ entries: [] }), {
          status: 200,
          headers: { "content-type": "application/json", etag: '"disk-v1"' },
        }),
    });
    await first.getSearchIndex();

    now = 5_000;
    const requests: Headers[] = [];
    const second = new DataClient({
      baseUrl: TEST_DATA_URL,
      cacheDir,
      cacheTtlMs: 1_000,
      now: () => now,
      fetchImpl: async (_input, init) => {
        requests.push(new Headers(init?.headers));
        return new Response(null, { status: 304, headers: { etag: '"disk-v1"' } });
      },
    });
    await second.getSearchIndex();
    assert.equal(requests[0]?.get("if-none-match"), '"disk-v1"');
    await second.getSearchIndex();
    assert.equal(requests.length, 1, "a 304 must refresh the cache TTL");
  } finally {
    await rm(cacheDir, { recursive: true, force: true });
  }
});

function isCode(code: string): (error: unknown) => boolean {
  return (error: unknown) => error instanceof ArthagraphError && error.code === code;
}
