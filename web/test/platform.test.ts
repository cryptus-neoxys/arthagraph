import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const webRoot = path.resolve(fileURLToPath(new URL("..", import.meta.url)));
const repoRoot = path.resolve(webRoot, "..");
const manifestPath = path.join(repoRoot, "config", "platform.json");
const helperUrl = pathToFileURL(path.join(repoRoot, "config", "platform.mjs")).href;

interface PlatformManifest {
  paths: Record<string, string>;
  guardrails: Record<string, number>;
  environments: Record<string, { site_origin: string; worker_name: string; r2_base_url: string }>;
  default_environment: string;
}

interface PlatformHelper {
  PLATFORM: PlatformManifest;
  PATHS: Record<string, string>;
  GUARDRAILS: Record<string, number>;
  ENVIRONMENTS: Record<
    string,
    { name: string; site_origin: string; worker_name: string; r2_base_url: string }
  >;
  resolveEnvironment: (
    name?: string,
    env?: Record<string, string | undefined>,
  ) => { name: string; site_origin: string; worker_name: string; r2_base_url: string };
  snapshotPrefix: (releaseId: string) => string;
}

const helper = (await import(helperUrl)) as PlatformHelper;
const manifest = JSON.parse(readFileSync(manifestPath, "utf8")) as PlatformManifest;

test("the TypeScript helper reads the canonical platform manifest", () => {
  assert.deepEqual(helper.PLATFORM, manifest);
  assert.deepEqual(helper.PATHS, manifest.paths);
  assert.deepEqual(helper.GUARDRAILS, manifest.guardrails);
  assert.deepEqual(
    Object.fromEntries(
      Object.entries(helper.ENVIRONMENTS).map(([name, target]) => [name, target.worker_name]),
    ),
    Object.fromEntries(
      Object.entries(manifest.environments).map(([name, target]) => [name, target.worker_name]),
    ),
  );
});

test("the environment matrix resolves overrides in the documented order", () => {
  const production = helper.resolveEnvironment("production", {});
  assert.equal(production.worker_name, "arthagraph-web");
  assert.equal(production.site_origin, "https://arthagraph.dev");

  const staging = helper.resolveEnvironment("staging", {
    PUBLIC_SITE_URL: "https://preview.example.test/",
    R2_PUBLIC_URL: "https://cdn.example.test/",
    CF_WORKER_NAME: "custom-worker",
  });
  assert.equal(staging.site_origin, "https://preview.example.test");
  assert.equal(staging.r2_base_url, "https://cdn.example.test");
  assert.equal(staging.worker_name, "custom-worker");

  const fromEnv = helper.resolveEnvironment(undefined, { ARTHAGRAPH_ENV: "local" });
  assert.equal(fromEnv.name, "local");
  assert.throws(() => helper.resolveEnvironment("nope", {}));
});

test("snapshot prefixes are immutable and reject path traversal", () => {
  assert.equal(
    helper.snapshotPrefix("rel-2026-11-30-deadbeef"),
    "/v1/snapshots/rel-2026-11-30-deadbeef",
  );
  assert.throws(() => helper.snapshotPrefix("../escape"));
  assert.throws(() => helper.snapshotPrefix(""));
});
