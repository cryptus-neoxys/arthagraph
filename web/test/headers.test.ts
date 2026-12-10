import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { resolveEnvironment } from "../../config/platform.mjs";
import { renderHeaders } from "../scripts/render-headers.mjs";

const webRoot = path.resolve(fileURLToPath(new URL("..", import.meta.url)));
const distDir = path.join(webRoot, "dist");
const headersPath = path.join(distDir, "_headers");
const workflowPath = path.resolve(webRoot, "..", ".github", "workflows", "ingest-and-publish.yml");
const workerPath = "/explore/duckdb-browser-mvp.worker.js";
const r2Origin = resolveEnvironment(undefined, process.env).r2_base_url;

interface HeaderLine {
  name: string;
  value: string | null;
  detach: boolean;
}

interface HeaderRule {
  pattern: string;
  headers: HeaderLine[];
}

function parseHeaders(text: string): HeaderRule[] {
  const rules: HeaderRule[] = [];
  let rule: HeaderRule | null = null;

  for (const rawLine of text.split(/\r?\n/)) {
    const line = rawLine.trimEnd();
    if (line.trim() === "" || line.trimStart().startsWith("#")) continue;

    if (!/^\s/.test(line)) {
      rule = { pattern: line.trim(), headers: [] };
      rules.push(rule);
      continue;
    }

    assert.ok(rule, `header line without a rule: ${line}`);
    const trimmed = line.trim();
    if (trimmed.startsWith("!")) {
      rule.headers.push({ name: trimmed.slice(1).trim(), value: null, detach: true });
      continue;
    }

    const separator = trimmed.indexOf(":");
    assert.ok(separator > 0, `malformed header line: ${line}`);
    rule.headers.push({
      name: trimmed.slice(0, separator).trim(),
      value: trimmed.slice(separator + 1).trim(),
      detach: false,
    });
  }

  return rules;
}

function matches(pattern: string, pathname: string): boolean {
  if (pattern === "/*") return true;
  if (pattern.endsWith("/*")) {
    const prefix = pattern.slice(0, -1);
    return pathname === prefix.slice(0, -1) || pathname.startsWith(prefix);
  }
  if (pattern.endsWith("/")) {
    return pathname === pattern || pathname === pattern.slice(0, -1);
  }
  return pathname === pattern;
}

/** Apply rules in file order, the way Cloudflare treats a `_headers` file. */
function appliedHeaders(rules: readonly HeaderRule[], pathname: string): Map<string, string[]> {
  const headers = new Map<string, string[]>();
  for (const rule of rules) {
    if (!matches(rule.pattern, pathname)) continue;
    for (const header of rule.headers) {
      const name = header.name.toLowerCase();
      if (header.detach) {
        headers.delete(name);
        continue;
      }
      const values = headers.get(name) ?? [];
      values.push(header.value ?? "");
      headers.set(name, values);
    }
  }
  return headers;
}

function cspFor(rules: readonly HeaderRule[], pathname: string): string {
  const values = appliedHeaders(rules, pathname).get("content-security-policy") ?? [];
  assert.equal(
    values.length,
    1,
    `${pathname} must have exactly one CSP header, got ${values.length}: ${values.join(" | ")}`,
  );
  return values[0];
}

function detachesCsp(rules: readonly HeaderRule[], pathname: string): boolean {
  return rules.some(
    (rule) =>
      matches(rule.pattern, pathname) &&
      rule.headers.some(
        (header) => header.detach && header.name.toLowerCase() === "content-security-policy",
      ),
  );
}

const built = existsSync(headersPath);
const rules = built ? parseHeaders(readFileSync(headersPath, "utf8")) : [];

test("the build emits the DuckDB worker and deployment files", {
  skip: built ? false : "run pnpm --filter web build before this test",
}, () => {
  assert.ok(existsSync(headersPath), "web/dist/_headers is missing");
  assert.ok(existsSync(path.join(distDir, ".assetsignore")), "web/dist/.assetsignore is missing");
  assert.ok(
    existsSync(path.join(distDir, "explore", "duckdb-browser-mvp.worker.js")),
    "the DuckDB worker must be emitted under /explore/",
  );
});

test("headers are generated from the platform manifest, not a checked-in copy", () => {
  assert.equal(
    existsSync(path.join(webRoot, "public", "_headers")),
    false,
    "web/public/_headers must stay deleted; the Astro build writes dist/_headers from config/platform.json",
  );
  const rendered = renderHeaders({ r2Origin: "https://r2.example.test" });
  assert.match(rendered, /connect-src 'self' https:\/\/r2\.example\.test/);
  assert.doesNotMatch(rendered, /pub-[a-f0-9]+\.r2\.dev/);
  assert.throws(
    () => renderHeaders({ r2Origin: "https://r2.example.test/prefix" }),
    /must not carry a path/,
  );
});

test("explore pages and the dedicated worker detach the global CSP and allow wasm", {
  skip: built ? false : "run pnpm --filter web build before this test",
}, () => {
  for (const pattern of ["/explore", "/explore/", "/explore/*", workerPath]) {
    const rule = rules.find((candidate) => candidate.pattern === pattern);
    assert.ok(rule, `missing header rule for ${pattern}`);
    assert.ok(
      rule.headers.some(
        (header) => header.detach && header.name.toLowerCase() === "content-security-policy",
      ),
      `${pattern} must detach the global CSP`,
    );
    const ownPolicies = rule.headers
      .filter((header) => !header.detach && header.name.toLowerCase() === "content-security-policy")
      .map((header) => header.value ?? "");
    assert.equal(ownPolicies.length, 1, `${pattern} must set exactly one CSP`);
    assert.match(ownPolicies[0], /script-src 'self' 'wasm-unsafe-eval'/);
  }

  for (const pathname of ["/explore", "/explore/", workerPath]) {
    assert.ok(detachesCsp(rules, pathname), `${pathname} must detach the global CSP`);
    const csp = cspFor(rules, pathname);
    assert.match(csp, /script-src 'self' 'wasm-unsafe-eval'/);
    assert.ok(csp.includes(r2Origin), `${pathname} CSP must allow the configured R2 origin`);
    assert.ok(
      csp.includes("https://extensions.duckdb.org"),
      `${pathname} CSP must allow DuckDB extensions`,
    );
  }

  assert.match(cspFor(rules, "/explore/"), /worker-src 'self' blob:/);
  assert.doesNotMatch(cspFor(rules, workerPath), /style-src/);
});

test("consumer pages stay locked down", {
  skip: built ? false : "run pnpm --filter web build before this test",
}, () => {
  for (const pathname of ["/", "/trade/hsn/12345678/", "/sector/chemicals/"]) {
    const csp = cspFor(rules, pathname);
    assert.doesNotMatch(csp, /wasm-unsafe-eval/);
    assert.match(csp, /script-src 'self'(;|$)/);
    assert.match(csp, /connect-src 'self'(;|$)/);
    assert.ok(!csp.includes("r2.dev"), `${pathname} must not allow R2`);
    assert.ok(!csp.includes("extensions.duckdb.org"), `${pathname} must not allow extensions`);
  }

  const embed = cspFor(rules, "/embed/trade/12345678/");
  assert.doesNotMatch(embed, /wasm-unsafe-eval/);
  assert.match(embed, /connect-src 'self';/);
  assert.match(embed, /frame-ancestors \*/);
});

test("edge security headers apply consistently and embeds opt out of framing denial", {
  skip: built ? false : "run pnpm --filter web build before this test",
}, () => {
  for (const pathname of [
    "/",
    "/explore/",
    "/trade/hsn/12345678/",
    "/api/v1/releases/latest.json",
  ]) {
    const headers = appliedHeaders(rules, pathname);
    assert.deepEqual(headers.get("x-content-type-options"), ["nosniff"], pathname);
    assert.deepEqual(headers.get("referrer-policy"), ["strict-origin-when-cross-origin"], pathname);
    assert.deepEqual(
      headers.get("permissions-policy"),
      ["camera=(), microphone=(), geolocation=()"],
      pathname,
    );
    assert.deepEqual(headers.get("x-frame-options"), ["DENY"], pathname);
  }

  const embedPath = "/embed/trade/12345678/";
  const embed = appliedHeaders(rules, embedPath);
  assert.equal(embed.get("x-frame-options"), undefined, "embed must detach X-Frame-Options");
  assert.ok(detachesCsp(rules, embedPath));
  assert.match(cspFor(rules, embedPath), /frame-ancestors \*/);
});

test("cache-control rules replace the global value instead of joining it", {
  skip: built ? false : "run pnpm --filter web build before this test",
}, () => {
  const cases: Array<[string, string]> = [
    ["/", "public, max-age=0, stale-while-revalidate=86400"],
    ["/_astro/app.js", "public, max-age=31536000, immutable"],
    ["/api/v1/sectors/chemicals.json", "public, max-age=300, stale-while-revalidate=86400"],
    ["/og/default.png", "public, max-age=86400, stale-while-revalidate=604800"],
    ["/explore/", "public, max-age=0, stale-while-revalidate=86400"],
    [workerPath, "public, max-age=0, must-revalidate"],
  ];
  for (const [pathname, expected] of cases) {
    const values = appliedHeaders(rules, pathname).get("cache-control") ?? [];
    assert.equal(values.length, 1, `${pathname} must emit exactly one Cache-Control`);
    assert.equal(values[0], expected, pathname);
  }
});

test("the publish workflow keeps _headers and .assetsignore", () => {
  const workflow = readFileSync(workflowPath, "utf8");
  assert.match(workflow, /include-hidden-files:\s*true/);
  assert.match(workflow, /cp web\/public\/\.assetsignore web\/dist\/\.assetsignore/);
  assert.match(workflow, /test -f web\/dist\/\.assetsignore/);
  assert.match(workflow, /test -f web\/dist\/_headers/);
  assert.match(workflow, /web\/dist/);
});
