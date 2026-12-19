import type { LicenseId, SearchIndexEntry, SearchIndexFile } from "@arthagraph/contracts";

import type { DataClient } from "../data-client.js";
import { isRecord } from "../data-client.js";
import { dataUnavailable } from "../errors.js";

export const SEARCH_INDEX_PATH = "search-index.json";

export function asSearchIndex(value: unknown): SearchIndexFile {
  if (!isRecord(value) || !Array.isArray(value.entries)) {
    throw dataUnavailable("The published search index is malformed.", {
      path: SEARCH_INDEX_PATH,
    });
  }
  const entries = value.entries.filter(isSearchEntry);
  if (entries.length !== value.entries.length) {
    throw dataUnavailable("The published search index contains invalid entries.", {
      path: SEARCH_INDEX_PATH,
    });
  }
  return value as unknown as SearchIndexFile;
}

function isSearchEntry(value: unknown): value is SearchIndexEntry {
  if (!isRecord(value)) {
    return false;
  }
  return (
    typeof value.id === "string" &&
    (value.kind === "sector" || value.kind === "entity" || value.kind === "hsn") &&
    typeof value.label === "string" &&
    typeof value.subtitle === "string" &&
    typeof value.href === "string" &&
    Array.isArray(value.keywords) &&
    value.keywords.every((keyword: unknown) => typeof keyword === "string") &&
    Array.isArray(value.sector_ids) &&
    value.sector_ids.every((sector: unknown) => typeof sector === "string") &&
    (value.hsn_code === null || typeof value.hsn_code === "string") &&
    (value.isin === null || typeof value.isin === "string")
  );
}

export async function loadSearchIndex(client: DataClient): Promise<SearchIndexFile> {
  return asSearchIndex(await client.getSearchIndex());
}

export interface ScoredEntry {
  entry: SearchIndexEntry;
  score: number;
}

const KIND_ORDER: Record<SearchIndexEntry["kind"], number> = {
  sector: 0,
  entity: 1,
  hsn: 2,
};

/**
 * Deterministic, dependency-free relevance score for the published index.
 * Exact identifiers win, then labels, then keywords, then subtitle text.
 */
export function scoreEntries(entries: readonly SearchIndexEntry[], query: string): ScoredEntry[] {
  const needle = query.trim().toLowerCase();
  if (!needle) {
    return [];
  }
  const tokens = needle.split(/\s+/).filter(Boolean);
  const scored: ScoredEntry[] = [];

  for (const entry of entries) {
    const label = entry.label.toLowerCase();
    const id = entry.id.toLowerCase();
    const isin = (entry.isin ?? "").toLowerCase();
    const hsn = (entry.hsn_code ?? "").toLowerCase();
    const subtitle = entry.subtitle.toLowerCase();
    const keywords = entry.keywords.map((keyword) => keyword.toLowerCase());

    let score = 0;
    if (isin && isin === needle) score = Math.max(score, 120);
    if (hsn && hsn === needle) score = Math.max(score, 115);
    if (id === needle) score = Math.max(score, 110);
    if (label === needle) score = Math.max(score, 100);
    if (label.startsWith(needle)) score = Math.max(score, 80);
    if (keywords.includes(needle)) score = Math.max(score, 70);
    if (label.includes(needle)) score = Math.max(score, 60);
    if (keywords.some((keyword) => keyword.includes(needle))) score = Math.max(score, 45);
    if (subtitle.includes(needle)) score = Math.max(score, 25);
    if (id.includes(needle)) score = Math.max(score, 20);

    if (score > 0 && tokens.length > 1) {
      const haystack = `${label} ${subtitle} ${keywords.join(" ")} ${id}`;
      if (tokens.every((token) => haystack.includes(token))) {
        score += 5;
      }
    }

    if (score > 0) {
      scored.push({ entry, score });
    }
  }

  return scored.sort((left, right) => {
    if (right.score !== left.score) {
      return right.score - left.score;
    }
    const kind = KIND_ORDER[left.entry.kind] - KIND_ORDER[right.entry.kind];
    if (kind !== 0) {
      return kind;
    }
    return left.entry.label.localeCompare(right.entry.label, "en");
  });
}

/**
 * Return the trailing `months` distinct reporting months. Slices carry sorted
 * ascending month strings, so a lexicographic set is enough.
 */
export function takeRecentMonths<T extends { month: string }>(
  points: readonly T[],
  months: number,
): T[] {
  const monthsSeen = [...new Set(points.map((point) => point.month))].sort();
  const keep = new Set(monthsSeen.slice(-months));
  return points.filter((point) => keep.has(point.month));
}

export function round(value: number, digits = 6): number {
  const factor = 10 ** digits;
  return Math.round(value * factor) / factor;
}

export function isLicenseList(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((item) => typeof item === "string");
}

const ALLOWED_LICENSES = new Set<LicenseId>([
  "DGCA-Website-Attributed-Reuse",
  "GODL-India",
  "Upstream-Attributed-NonCommercial-Research",
]);

/** Keep only the frozen license identifiers, falling back to the manifest. */
export function normalizeLicenses(value: unknown, fallback: readonly LicenseId[]): LicenseId[] {
  if (Array.isArray(value)) {
    const licenses = value.filter(
      (item): item is LicenseId =>
        typeof item === "string" && ALLOWED_LICENSES.has(item as LicenseId),
    );
    if (licenses.length > 0) {
      return licenses;
    }
  }
  return [...fallback];
}
