import type { ReleaseManifest } from "@arthagraph/contracts";

import { PARQUET_FILES, type ParquetFile, PROD_PARQUET_BASE_URL } from "./config";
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

function parquetPathToUrl(base: string, path: string): string {
  const prefix = "v1/";
  if (!path.startsWith(prefix)) {
    throw new Error(`Manifest Parquet path is outside /v1: ${path}`);
  }
  return `${base}/${path.slice(prefix.length)}`;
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
  const files = manifest.files.map((file) => file.path);
  const urls = {} as Record<ParquetFile, readonly string[]>;
  for (const file of PARQUET_FILES) {
    const relation = file.replace(/\.parquet$/, "");
    const paths = files.filter(
      (path) => path === `v1/${file}` || path.startsWith(`v1/${relation}/year=`),
    );
    if (paths.length === 0) {
      throw new Error(`Release manifest has no ${file} Parquet object.`);
    }
    urls[file] = paths.map((path) => parquetPathToUrl(base, path));
  }
  return urls;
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
