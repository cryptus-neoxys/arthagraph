import { createHash } from "node:crypto";
import { mkdir, readFile, rename, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import type { ReleaseManifest, SearchIndexFile } from "@arthagraph/contracts";

import { DEFAULT_CACHE_TTL_SECONDS, USER_AGENT } from "./config.js";
import { ArthagraphError, dataUnavailable, notFound } from "./errors.js";

export type FetchLike = (input: string | URL | Request, init?: RequestInit) => Promise<Response>;

export interface DataClientOptions {
  baseUrl: string;
  /** Directory for the temp cache. `null` disables disk caching. */
  cacheDir?: string | null;
  cacheTtlMs?: number;
  requestTimeoutMs?: number;
  fetchImpl?: FetchLike;
  now?: () => number;
}

interface CacheEntry {
  fetchedAt: number;
  value: unknown;
  etag?: string;
}

interface DiskCacheEntry {
  url: string;
  fetched_at: number;
  value: unknown;
  etag?: string;
}

interface StaleEntry {
  fetchedAt: number;
  value: unknown;
  etag?: string;
}

type CacheLookup =
  | { hit: true; value: unknown }
  | { hit: false; etag?: string; stale?: StaleEntry };

const MEMORY_CACHE_LIMIT = 64;

/**
 * Reads the public, precompiled v1 JSON slices over HTTPS.
 *
 * There is no database, API key, or backend: every request is a static GET
 * against the release prefix, and successful bodies are cached in the OS temp
 * directory for the configured TTL. Failed lookups are never cached.
 */
export class DataClient {
  readonly baseUrl: string;
  private readonly cacheDir: string | null;
  private readonly cacheTtlMs: number;
  private readonly requestTimeoutMs: number;
  private readonly fetchImpl: FetchLike;
  private readonly now: () => number;
  private readonly memory = new Map<string, CacheEntry>();

  constructor(options: DataClientOptions) {
    this.baseUrl = options.baseUrl.replace(/\/+$/, "");
    this.cacheDir =
      options.cacheDir === undefined ? join(tmpdir(), "arthagraph-mcp-cache") : options.cacheDir;
    this.cacheTtlMs = options.cacheTtlMs ?? DEFAULT_CACHE_TTL_SECONDS * 1000;
    this.requestTimeoutMs = options.requestTimeoutMs ?? 10_000;
    this.fetchImpl = options.fetchImpl ?? fetch;
    this.now = options.now ?? Date.now;
  }

  /** Absolute URL of a slice relative to the configured release prefix. */
  sourceUrl(relativePath: string): string {
    return `${this.baseUrl}/${normalizeRelativePath(relativePath)}`;
  }

  async getManifest(): Promise<ReleaseManifest> {
    let value: ReleaseManifest;
    try {
      value = await this.getJson<ReleaseManifest>("releases/latest.json", (raw) => {
        if (
          !isRecord(raw) ||
          typeof raw.release_id !== "string" ||
          typeof raw.snapshot_date !== "string" ||
          typeof raw.generated_at_utc !== "string" ||
          typeof raw.pipeline_git_sha !== "string" ||
          typeof raw.api_base_path !== "string" ||
          !Array.isArray(raw.files) ||
          !Array.isArray(raw.licenses)
        ) {
          throw dataUnavailable("The release manifest is malformed.", {
            path: "releases/latest.json",
          });
        }
        return raw as unknown as ReleaseManifest;
      });
    } catch (error) {
      if (error instanceof ArthagraphError && error.code === "NOT_FOUND") {
        throw dataUnavailable("The release manifest is not published.", {
          path: "releases/latest.json",
        });
      }
      throw error;
    }
    return value;
  }

  async getSearchIndex(): Promise<SearchIndexFile> {
    return this.getJson<SearchIndexFile>("search-index.json", (raw) => {
      if (!isRecord(raw) || !Array.isArray(raw.entries)) {
        throw dataUnavailable("The search index is malformed.", { path: "search-index.json" });
      }
      return raw as unknown as SearchIndexFile;
    });
  }

  /**
   * Fetch and parse one JSON slice. Throws a structured `ArthagraphError` for
   * missing slices (`NOT_FOUND`), transport and upstream failures
   * (`DATA_UNAVAILABLE`), and invalid JSON (`DATA_UNAVAILABLE`).
   *
   * Pass `validate` for schema checks that must run before the body is cached:
   * a malformed 200 response is returned once and never persisted.
   */
  async getJson<T>(relativePath: string, validate?: (value: unknown) => T): Promise<T> {
    const path = normalizeRelativePath(relativePath);
    const url = this.sourceUrl(path);
    const key = cacheKey(url);

    const cached = await this.readCache(key, url);
    if (cached.hit) {
      return cached.value as T;
    }

    let response: Response;
    try {
      const headers: Record<string, string> = {
        Accept: "application/json",
        "User-Agent": USER_AGENT,
      };
      if (cached.hit === false && cached.etag) {
        // Revalidate instead of re-downloading: a 304 avoids a second R2
        // Class B response body and keeps repeated agent calls cheap.
        headers["If-None-Match"] = cached.etag;
      }
      response = await this.fetchImpl(url, {
        method: "GET",
        headers,
        signal: AbortSignal.timeout(this.requestTimeoutMs),
      });
    } catch (error) {
      if (error instanceof ArthagraphError) {
        throw error;
      }
      throw dataUnavailable(
        "ArthaGraph static data is unreachable. Check ARTHAGRAPH_DATA_URL or retry later.",
        { path },
      );
    }

    if (response.status === 304) {
      if (cached.hit === false && cached.stale) {
        const etag = response.headers.get("etag") ?? cached.stale.etag;
        await this.storeCache(key, url, cached.stale.value, etag);
        return cached.stale.value as T;
      }
      throw dataUnavailable("The ArthaGraph data endpoint returned an unexpected 304.", { path });
    }
    if (response.status === 404) {
      throw notFound("No static slice is published for this request.", { path });
    }
    if (!response.ok) {
      throw dataUnavailable(`The ArthaGraph data endpoint returned HTTP ${response.status}.`, {
        path,
        status: response.status,
      });
    }

    let value: unknown;
    try {
      value = await response.json();
    } catch {
      throw dataUnavailable("The ArthaGraph data endpoint returned invalid JSON.", { path });
    }
    if (value === null || typeof value !== "object") {
      throw dataUnavailable("The ArthaGraph slice is not a JSON object.", { path });
    }

    const result = validate ? validate(value) : (value as T);
    await this.storeCache(key, url, value, response.headers.get("etag") ?? undefined);
    return result;
  }

  private async readCache(key: string, url: string): Promise<CacheLookup> {
    if (this.cacheTtlMs <= 0) {
      return { hit: false };
    }
    const now = this.now();
    let stale: StaleEntry | undefined;
    const memory = this.memory.get(key);
    if (memory) {
      if (now - memory.fetchedAt <= this.cacheTtlMs) {
        return { hit: true, value: memory.value };
      }
      stale = { fetchedAt: memory.fetchedAt, value: memory.value, etag: memory.etag };
      this.memory.delete(key);
    }

    if (!this.cacheDir) {
      return stale ? { hit: false, etag: stale.etag, stale } : { hit: false };
    }

    try {
      const raw = await readFile(join(this.cacheDir, `${key}.json`), "utf8");
      const entry = JSON.parse(raw) as DiskCacheEntry;
      if (entry.url !== url || typeof entry.fetched_at !== "number") {
        return stale ? { hit: false, etag: stale.etag, stale } : { hit: false };
      }
      if (now - entry.fetched_at <= this.cacheTtlMs) {
        this.remember(key, entry.fetched_at, entry.value, entry.etag);
        return { hit: true, value: entry.value };
      }
      stale = { fetchedAt: entry.fetched_at, value: entry.value, etag: entry.etag };
      return { hit: false, etag: stale.etag, stale };
    } catch {
      return stale ? { hit: false, etag: stale.etag, stale } : { hit: false };
    }
  }

  private async storeCache(key: string, url: string, value: unknown, etag?: string): Promise<void> {
    if (this.cacheTtlMs <= 0) {
      return;
    }
    const fetchedAt = this.now();
    this.remember(key, fetchedAt, value, etag);

    if (!this.cacheDir) {
      return;
    }

    try {
      await mkdir(this.cacheDir, { recursive: true });
      const file = join(this.cacheDir, `${key}.json`);
      const temp = `${file}.${process.pid}.tmp`;
      const payload = JSON.stringify({
        url,
        fetched_at: fetchedAt,
        value,
        ...(etag ? { etag } : {}),
      } satisfies DiskCacheEntry);
      await writeFile(temp, payload, "utf8");
      await rename(temp, file);
    } catch {
      // The cache is a speed-up, not a correctness requirement.
    }
  }

  private remember(key: string, fetchedAt: number, value: unknown, etag?: string): void {
    this.memory.delete(key);
    this.memory.set(key, { fetchedAt, value, ...(etag ? { etag } : {}) });
    while (this.memory.size > MEMORY_CACHE_LIMIT) {
      const oldest = this.memory.keys().next().value;
      if (oldest === undefined) {
        break;
      }
      this.memory.delete(oldest);
    }
  }
}

function normalizeRelativePath(relativePath: string): string {
  const path = relativePath.replace(/^\/+/, "");
  if (!path || path.includes("..") || path.includes("\\") || path.includes("\0")) {
    throw new ArthagraphError("INVALID_INPUT", "Invalid static data path.");
  }
  return path;
}

function cacheKey(url: string): string {
  return createHash("sha256").update(url).digest("hex");
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
