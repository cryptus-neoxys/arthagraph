import type { ReleaseManifest } from "@arthagraph/contracts";

import { PARQUET_FILES, type ParquetFile, PROD_PARQUET_BASE_URL } from "./config";
import { parquetPathToUrl, selectParquetPaths } from "./manifest-paths";
import type { ResolvedSources } from "./types";

function absoluteBase(value: string): string {
  const trimmed = value.trim();
  if (!trimmed) return "";
  return new URL(trimmed, window.location.origin).toString().replace(/\/+$/, "");
}

function absoluteUrl(value: string): string {
  return new URL(value, window.location.origin).toString();
}

function manifestUrl(): string {
  return new URL("/api/v1/releases/latest.json", window.location.origin).toString();
}

async function partitionedUrls(base: string): Promise<Record<ParquetFile, readonly string[]>> {
  const response = await fetch(manifestUrl(), {
    headers: { Accept: "application/json" },
  });
  if (!response.ok) {
    throw new Error(
      `Could not load the release manifest from /api/v1/releases/latest.json (HTTP ${response.status}).`,
    );
  }
  const manifest = (await response.json()) as ReleaseManifest;
  const resolved = await immutableFiles(base, manifest);
  const urls = {} as Record<ParquetFile, readonly string[]>;
  for (const file of PARQUET_FILES) {
    const paths = selectParquetPaths(resolved.files, file, resolved.snapshotId);
    if (paths.length === 0) {
      throw new Error(`Release manifest has no ${file} Parquet object.`);
    }
    urls[file] = paths.map((path) => parquetPathToUrl(base, path));
  }
  return urls;
}

interface ResolvedManifestFiles {
  files: string[];
  snapshotId: string | null;
}

/**
 * Prefer the immutable per-release snapshot when the publisher has uploaded
 * one. The stable `/v1/fact_*` objects are still mirrored for three-line
 * DuckDB CLI snippets, but a mid-deploy sync must never invalidate an active
 * browser range read. Snapshot manifests live beside the objects they list.
 */
async function immutableFiles(
  base: string,
  manifest: ReleaseManifest,
): Promise<ResolvedManifestFiles> {
  const stable = manifest.files.map((file) => file.path);
  const releaseId = manifest.release_id;
  if (typeof releaseId !== "string" || releaseId.length === 0) {
    return { files: stable, snapshotId: null };
  }
  const snapshotManifestUrl = `${base}/snapshots/${encodeURIComponent(releaseId)}/manifest.json`;
  try {
    const response = await fetch(snapshotManifestUrl, {
      headers: { Accept: "application/json" },
    });
    if (!response.ok) {
      return { files: stable, snapshotId: null };
    }
    const snapshot = (await response.json()) as ReleaseManifest;
    if (snapshot.release_id !== releaseId || !Array.isArray(snapshot.files)) {
      return { files: stable, snapshotId: null };
    }
    return {
      files: snapshot.files.map((file) => file.path),
      snapshotId: releaseId,
    };
  } catch {
    // A missing or unreachable snapshot is a normal pre-upgrade condition.
    return { files: stable, snapshotId: null };
  }
}

export async function resolveSources(configuredBase: string): Promise<ResolvedSources> {
  const base = absoluteBase(configuredBase) || PROD_PARQUET_BASE_URL;

  if (import.meta.env.DEV) {
    const { DEV_FIXTURE_URLS } = await import("./dev-fixtures");
    const urls = {} as Record<ParquetFile, readonly string[]>;
    for (const file of PARQUET_FILES) {
      urls[file] = [absoluteUrl(DEV_FIXTURE_URLS[file])];
    }
    return { urls, baseUrl: PROD_PARQUET_BASE_URL, local: true };
  }

  return {
    urls: await partitionedUrls(base),
    baseUrl: base,
    local: false,
  };
}
