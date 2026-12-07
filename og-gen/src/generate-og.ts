import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { parseArgs } from "node:util";
import { planCards } from "./cards.js";
import { loadInput } from "./data.js";
import { compareStrings, safeFileStem } from "./format.js";
import { invocationDir, repoRoot, toPosixPath } from "./paths.js";
import { renderCardPng } from "./render.js";
import { type LoadedFonts, loadFonts, RENDERER_VERSION } from "./theme.js";
import type {
  GenerateOgOptions,
  GenerateOgResult,
  OgCacheEntry,
  OgCacheFile,
  OgManifest,
  OgManifestCard,
  PlannedCard,
} from "./types.js";

export const MAX_CARD_BYTES = 120 * 1024;
const PNG_MAGIC = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
const CACHE_VERSION = 1 as const;

interface RenderPlan {
  readonly key: string;
  readonly path: string;
  readonly relativePath: string;
  readonly inputHash: string;
  readonly card: PlannedCard;
}

function sha256(value: string | Buffer): string {
  return createHash("sha256").update(value).digest("hex");
}

/** Sort keys recursively so cache hashes never depend on object insertion order. */
function stableStringify(value: unknown): string {
  if (Array.isArray(value)) {
    return `[${value.map((entry) => stableStringify(entry)).join(",")}]`;
  }
  if (typeof value === "object" && value !== null) {
    const record = value as Record<string, unknown>;
    const keys = Object.keys(record).sort(compareStrings);
    return `{${keys
      .map((key) => `${JSON.stringify(key)}:${stableStringify(record[key])}`)
      .join(",")}}`;
  }
  return JSON.stringify(value) ?? "null";
}

/** Read a PNG's dimensions without a dependency, and prove the magic bytes. */
export function inspectPng(buffer: Buffer): { readonly width: number; readonly height: number } {
  if (buffer.length < 24 || !buffer.subarray(0, 8).equals(PNG_MAGIC)) {
    throw new Error("Rendered output is not a valid PNG");
  }
  return {
    width: buffer.readUInt32BE(16),
    height: buffer.readUInt32BE(20),
  };
}

function readCache(path: string, rendererVersion: string): Map<string, OgCacheEntry> {
  if (!existsSync(path)) return new Map();
  try {
    const parsed = JSON.parse(readFileSync(path, "utf8")) as Partial<OgCacheFile>;
    if (parsed.version !== CACHE_VERSION || parsed.renderer_version !== rendererVersion) {
      return new Map();
    }
    const entries = parsed.entries ?? {};
    return new Map(Object.entries(entries));
  } catch {
    return new Map();
  }
}

function writeCache(
  path: string,
  rendererVersion: string,
  entries: Map<string, OgCacheEntry>,
): void {
  const sorted: Record<string, OgCacheEntry> = {};
  for (const key of [...entries.keys()].sort(compareStrings)) {
    const entry = entries.get(key);
    if (entry !== undefined) sorted[key] = entry;
  }
  const payload: OgCacheFile = {
    version: CACHE_VERSION,
    renderer_version: rendererVersion,
    entries: sorted,
  };
  writeFileSync(path, `${JSON.stringify(payload, null, 2)}\n`, "utf8");
}

function planRender(
  cards: readonly PlannedCard[],
  fonts: LoadedFonts,
  outDir: string,
): readonly RenderPlan[] {
  const seen = new Set<string>();
  return cards.map((card) => {
    const key = card.type === "default" ? "default" : `${card.type}/${safeFileStem(card.id)}`;
    if (seen.has(key)) throw new Error(`Duplicate card output ${key}`);
    seen.add(key);
    const relativePath = card.type === "default" ? "default.png" : `${key}.png`;
    const inputHash = sha256(
      stableStringify({
        renderer: RENDERER_VERSION,
        fonts: fonts.signature,
        model: card.model,
      }),
    );
    return {
      key,
      path: join(outDir, relativePath),
      relativePath,
      inputHash,
      card,
    };
  });
}

function toManifestCard(plan: RenderPlan, sha: string, bytes: number): OgManifestCard {
  return {
    id: plan.key,
    type: plan.card.type,
    canonical_id: plan.card.model.canonicalId,
    path: plan.relativePath,
    sha256: sha,
    bytes,
    width: 1200,
    height: 630,
    source_file: plan.card.sourceFile,
    as_of_month: plan.card.model.asOf,
    license: plan.card.model.license,
  };
}

/**
 * Build every OG card from validated slices. Content hashes include the slice
 * model, vendored fonts, palette, and renderer version, so unchanged cards skip
 * rasterization while any real change forces a fresh PNG.
 */
export async function generateOgCards(options: GenerateOgOptions): Promise<GenerateOgResult> {
  const outDir = options.outDir;
  const rendererVersion = options.rendererVersion ?? RENDERER_VERSION;
  const cachePath = options.cachePath ?? join(outDir, ".og-cache.json");
  const fonts = loadFonts();
  const bundle = loadInput(options.inputDir);
  const planned = planCards(bundle);
  if (planned.length === 0) {
    throw new Error(`No cards planned from ${options.inputDir}`);
  }

  mkdirSync(outDir, { recursive: true });
  const cache = readCache(cachePath, rendererVersion);
  const nextCache = new Map<string, OgCacheEntry>();
  const manifestCards: OgManifestCard[] = [];
  let rendered = 0;
  let skipped = 0;

  for (const plan of planRender(planned, fonts, outDir)) {
    const cached = cache.get(plan.key);
    if (
      options.force !== true &&
      cached !== undefined &&
      cached.input_hash === plan.inputHash &&
      cached.path === plan.relativePath &&
      existsSync(plan.path)
    ) {
      const bytes = readFileSync(plan.path);
      const digest = sha256(bytes);
      if (bytes.length === cached.bytes && digest === cached.sha256) {
        const info = inspectPng(bytes);
        if (info.width === 1200 && info.height === 630) {
          manifestCards.push(toManifestCard(plan, digest, bytes.length));
          nextCache.set(plan.key, cached);
          skipped += 1;
          continue;
        }
      }
    }

    const png = await renderCardPng(plan.card.model, fonts);
    const info = inspectPng(png);
    if (info.width !== 1200 || info.height !== 630) {
      throw new Error(`${plan.key} rendered at ${info.width}x${info.height}, expected 1200x630`);
    }
    if (png.length > MAX_CARD_BYTES) {
      throw new Error(
        `${plan.key} is ${png.length} bytes, over the ${MAX_CARD_BYTES}-byte OG budget`,
      );
    }
    const digest = sha256(png);
    mkdirSync(dirname(plan.path), { recursive: true });
    writeFileSync(plan.path, png);
    const entry: OgCacheEntry = {
      input_hash: plan.inputHash,
      sha256: digest,
      bytes: png.length,
      path: plan.relativePath,
    };
    nextCache.set(plan.key, entry);
    manifestCards.push(toManifestCard(plan, digest, png.length));
    rendered += 1;
  }

  writeCache(cachePath, rendererVersion, nextCache);

  const manifest: OgManifest = {
    schema_version: "1.0.0",
    generator: "og-gen",
    renderer_version: rendererVersion,
    generated_at_utc: bundle.snapshot,
    input: {
      source: bundle.source,
      snapshot: bundle.snapshotDate,
    },
    cards: manifestCards,
    total_bytes: manifestCards.reduce((sum, card) => sum + card.bytes, 0),
  };
  const manifestPath = join(outDir, "manifest.json");
  writeFileSync(manifestPath, `${JSON.stringify(manifest, null, 2)}\n`, "utf8");

  return {
    outDir,
    manifestPath,
    cards: manifestCards,
    rendered,
    skipped,
  };
}

function defaultPaths(): { readonly inputDir: string; readonly outDir: string } {
  const root = repoRoot();
  return {
    inputDir: join(root, "contracts", "fixtures", "api", "v1"),
    outDir: join(root, "web", "public", "og"),
  };
}

function isMain(): boolean {
  const entry = process.argv[1];
  return entry !== undefined && pathToFileURL(entry).href === import.meta.url;
}

async function main(): Promise<void> {
  const defaults = defaultPaths();
  const { values } = parseArgs({
    options: {
      input: { type: "string", default: defaults.inputDir },
      out: { type: "string", default: defaults.outDir },
      cache: { type: "string" },
      force: { type: "boolean", default: false },
      help: { type: "boolean", default: false },
    },
    allowPositionals: false,
  });

  if (values.help) {
    process.stdout.write(
      [
        "Usage: pnpm --filter @arthagraph/og-gen generate-og -- [options]",
        "  --input <dir>   Compiled JSON slices (default: contracts/fixtures/api/v1)",
        "  --out <dir>     PNG output directory (default: web/public/og)",
        "  --cache <file>  Cache path (default: <out>/.og-cache.json)",
        "  --force         Ignore cache and re-render every card",
        "",
      ].join("\n"),
    );
    return;
  }

  const base = invocationDir();
  const result = await generateOgCards({
    inputDir: resolve(base, values.input),
    outDir: resolve(base, values.out),
    ...(values.cache === undefined ? {} : { cachePath: resolve(base, values.cache) }),
    force: values.force,
  });

  process.stdout.write(
    `og-gen: ${result.cards.length} cards (${result.rendered} rendered, ${result.skipped} cached) -> ${toPosixPath(
      relative(process.cwd(), result.outDir),
    )}\nmanifest: ${toPosixPath(relative(process.cwd(), result.manifestPath))}\n`,
  );
}

if (isMain()) {
  main().catch((error: unknown) => {
    const message = error instanceof Error ? error.message : String(error);
    process.stderr.write(`og-gen: ${message}\n`);
    process.exitCode = 1;
  });
}
