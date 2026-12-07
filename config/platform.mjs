/**
 * Thin ESM reader for `config/platform.json`.
 *
 * Web, MCP, og-gen, and GitHub helper scripts import this module so the
 * manifest stays the single source of truth. Node 22+ is required (the repo
 * already pins Node >= 22.23.4).
 */
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const configPath = join(here, "platform.json");

export const PLATFORM = JSON.parse(readFileSync(configPath, "utf8"));
export const PATHS = Object.freeze({ ...PLATFORM.paths });
export const GUARDRAILS = Object.freeze({ ...PLATFORM.guardrails });
export const ENVIRONMENTS = Object.freeze(
  Object.fromEntries(
    Object.entries(PLATFORM.environments).map(([name, target]) => [
      name,
      Object.freeze({ name, ...target }),
    ]),
  ),
);
export const OVERRIDES = Object.freeze({ ...PLATFORM.overrides });
export const DEFAULT_ENVIRONMENT = PLATFORM.default_environment;

const ENVIRONMENT_NAMES = new Set(Object.keys(ENVIRONMENTS));

/**
 * Resolve a named deployment target, applying explicit overrides.
 *
 * Precedence: argument, then `ARTHAGRAPH_ENV`, then the manifest default.
 * Non-empty `PUBLIC_SITE_URL`, `R2_PUBLIC_URL`, and `CF_WORKER_NAME` win.
 */
export function resolveEnvironment(name, env = process.env) {
  const selected = (name || env.ARTHAGRAPH_ENV || DEFAULT_ENVIRONMENT).trim();
  if (!ENVIRONMENT_NAMES.has(selected)) {
    throw new Error(
      `unknown platform environment ${JSON.stringify(selected)}; expected one of ${[
        ...ENVIRONMENT_NAMES,
      ]
        .sort()
        .join(", ")}`,
    );
  }
  const target = ENVIRONMENTS[selected];
  return Object.freeze({
    name: target.name,
    site_origin: (env[OVERRIDES.site_origin] || target.site_origin).trim().replace(/\/+$/, ""),
    worker_name: (env[OVERRIDES.worker_name] || target.worker_name).trim(),
    r2_base_url: (env[OVERRIDES.r2_base_url] || target.r2_base_url).trim().replace(/\/+$/, ""),
  });
}

/** Immutable R2 prefix for one release id, without a trailing slash. */
export function snapshotPrefix(releaseId) {
  if (
    typeof releaseId !== "string" ||
    !releaseId ||
    releaseId.includes("/") ||
    releaseId.includes("..")
  ) {
    throw new Error(`invalid release id: ${JSON.stringify(releaseId)}`);
  }
  return `${PATHS.snapshots}/${releaseId}`;
}
