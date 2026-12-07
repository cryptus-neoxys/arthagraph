import { tmpdir } from "node:os";
import { join } from "node:path";

import type { LicenseId, ReleaseManifest } from "@arthagraph/contracts";

/** Public R2 bucket that serves the precompiled API slices under /api/v1. */
export const DEFAULT_DATA_URL = "https://pub-0330868ba7d241258cc9e2e95fd51fab.r2.dev/api/v1";

/** Static slices change only when a release is published, so 15 minutes is plenty. */
export const DEFAULT_CACHE_TTL_SECONDS = 900;

export const DEFAULT_REQUEST_TIMEOUT_SECONDS = 10;

export const USER_AGENT = "arthagraph-mcp/0.1.0 (+https://arthagraph.dev)";

export interface ServerConfig {
  dataUrl: string;
  /** `null` disables the on-disk cache. */
  cacheDir: string | null;
  cacheTtlMs: number;
  requestTimeoutMs: number;
}

export function normalizeDataUrl(raw: string): string {
  const value = raw.trim();
  if (!value) {
    throw new Error("ARTHAGRAPH_DATA_URL must not be empty");
  }
  let parsed: URL;
  try {
    parsed = new URL(value);
  } catch {
    throw new Error("ARTHAGRAPH_DATA_URL must be an absolute http(s) URL");
  }
  if (parsed.protocol !== "https:" && parsed.protocol !== "http:") {
    throw new Error("ARTHAGRAPH_DATA_URL must use http or https");
  }
  if (parsed.search || parsed.hash) {
    throw new Error("ARTHAGRAPH_DATA_URL must not include a query string or fragment");
  }
  return parsed.toString().replace(/\/+$/, "");
}

export function defaultCacheDir(): string {
  return join(tmpdir(), "arthagraph-mcp-cache");
}

export function readServerConfig(env: NodeJS.ProcessEnv = process.env): ServerConfig {
  const dataUrl = normalizeDataUrl(env.ARTHAGRAPH_DATA_URL ?? DEFAULT_DATA_URL);
  const cacheDirEnv = env.ARTHAGRAPH_CACHE_DIR?.trim();
  const cacheTtlSeconds = parsePositiveInteger(
    env.ARTHAGRAPH_CACHE_TTL_SECONDS,
    DEFAULT_CACHE_TTL_SECONDS,
  );
  const requestTimeoutSeconds = parsePositiveInteger(
    env.ARTHAGRAPH_REQUEST_TIMEOUT_SECONDS,
    DEFAULT_REQUEST_TIMEOUT_SECONDS,
  );
  return {
    dataUrl,
    cacheDir: cacheDirEnv === "off" ? null : cacheDirEnv || defaultCacheDir(),
    cacheTtlMs: cacheTtlSeconds * 1000,
    requestTimeoutMs: requestTimeoutSeconds * 1000,
  };
}

function parsePositiveInteger(raw: string | undefined, fallback: number): number {
  if (raw === undefined || raw.trim() === "") {
    return fallback;
  }
  const value = Number.parseInt(raw, 10);
  return Number.isFinite(value) && value > 0 ? value : fallback;
}

export type ReleaseLicense = LicenseId;

export interface ReleaseSnapshot {
  release_id: string;
  snapshot_date: string;
  generated_at_utc: string;
  pipeline_git_sha: string;
  api_base_url: string;
  data_url: string;
}

export function snapshotFromManifest(manifest: ReleaseManifest, dataUrl: string): ReleaseSnapshot {
  return {
    release_id: manifest.release_id,
    snapshot_date: manifest.snapshot_date,
    generated_at_utc: manifest.generated_at_utc,
    pipeline_git_sha: manifest.pipeline_git_sha,
    api_base_url: manifest.api_base_path,
    data_url: dataUrl,
  };
}
