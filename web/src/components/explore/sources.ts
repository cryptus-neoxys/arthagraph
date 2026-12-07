import { PARQUET_FILES, type ParquetFile, PROD_PARQUET_BASE_URL } from "./config";
import type { ResolvedSources } from "./types";

function absoluteBase(value: string): string {
  const trimmed = value.trim();
  if (!trimmed) return "";
  return new URL(trimmed, window.location.origin).toString().replace(/\/+$/, "");
}

function urlsFromBase(base: string): Record<ParquetFile, string> {
  return Object.fromEntries(PARQUET_FILES.map((file) => [file, `${base}/${file}`])) as Record<
    ParquetFile,
    string
  >;
}

function absoluteUrl(value: string): string {
  return new URL(value, window.location.origin).toString();
}

export async function resolveSources(configuredBase: string): Promise<ResolvedSources> {
  const base = absoluteBase(configuredBase);
  if (base) {
    return { urls: urlsFromBase(base), baseUrl: base, local: false };
  }

  if (import.meta.env.DEV) {
    const { DEV_FIXTURE_URLS } = await import("./dev-fixtures");
    const urls = Object.fromEntries(
      PARQUET_FILES.map((file) => [file, absoluteUrl(DEV_FIXTURE_URLS[file])]),
    ) as Record<ParquetFile, string>;
    return { urls, baseUrl: PROD_PARQUET_BASE_URL, local: true };
  }

  return {
    urls: urlsFromBase(PROD_PARQUET_BASE_URL),
    baseUrl: PROD_PARQUET_BASE_URL,
    local: false,
  };
}
