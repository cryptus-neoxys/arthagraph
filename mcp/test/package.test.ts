import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import test from "node:test";

interface PackageManifest {
  bin?: unknown;
}

function readPackageManifest(): PackageManifest {
  const source = readFileSync(join(process.cwd(), "package.json"), "utf8");
  return JSON.parse(source) as PackageManifest;
}

test("package bin entries omit the leading ./ that npm strips on publish", () => {
  const manifest = readPackageManifest();
  assert.ok(
    manifest.bin !== null && typeof manifest.bin === "object",
    "package.bin must be an object",
  );

  const bin = manifest.bin as Record<string, unknown>;
  const entries = Object.entries(bin);
  assert.ok(entries.length > 0, "package.bin must declare at least one entry");

  for (const [name, value] of entries) {
    assert.equal(typeof value, "string", `bin[${name}] must be a string`);
    assert.ok(
      typeof value === "string" && !value.startsWith("./"),
      `bin[${name}] must not start with "./"`,
    );
  }

  assert.equal(bin["arthagraph-mcp"], "dist/cli.js");
});
