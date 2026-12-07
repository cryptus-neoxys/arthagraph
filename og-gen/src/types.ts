/**
 * Shared types for the build-time OG card and release-notes generators.
 *
 * Everything here is derived from the frozen contracts in
 * `contracts/ts/src/types.ts` or from build metadata. No type in this file is a
 * second source of truth for a public JSON shape.
 */

export type CardType = "default" | "sector" | "entity" | "hsn" | "divergence";

export type Tone = "positive" | "negative" | "neutral" | "warning" | "accent";

export interface DeltaPill {
  readonly text: string;
  readonly tone: Tone;
}

export interface StatItem {
  readonly label: string;
  readonly value: string;
  readonly tone?: Tone;
}

export interface ChartPoint {
  /** ISO month, `YYYY-MM-01`. */
  readonly month: string;
  readonly value: number;
}

export interface ChartSeries {
  readonly label: string;
  /** Base colour from the shared palette. */
  readonly color: string;
  readonly values: readonly ChartPoint[];
  /** Bars are coloured by sign when present. */
  readonly signedColors?: { readonly positive: string; readonly negative: string };
}

export interface ChartModel {
  readonly kind: "bars" | "lines";
  /** `zero` draws signed bars around a baseline; `bottom` draws them from the floor. */
  readonly baseline: "zero" | "bottom";
  readonly series: readonly ChartSeries[];
  readonly axisLabel: string;
  /** Short month labels, one per point in the first series. */
  readonly monthLabels: readonly string[];
  readonly periodLabel: string;
  readonly emptyLabel?: string;
}

export interface CardModel {
  readonly type: CardType;
  readonly typeLabel: string;
  /** Stable filename stem: slug, ISIN, or HSN code. */
  readonly id: string;
  readonly canonicalLabel: string;
  readonly canonicalId: string;
  readonly title: string;
  readonly subtitle: string;
  readonly heroLabel: string;
  readonly heroNumber: string;
  readonly heroUnit: string;
  readonly heroTone: Tone;
  readonly delta: DeltaPill | null;
  readonly warning: string | null;
  readonly stats: readonly StatItem[];
  readonly chart: ChartModel;
  readonly source: string;
  readonly license: string;
  /** Exact upstream date, `YYYY-MM-DD`. */
  readonly asOf: string;
  readonly permalink: string;
}

export interface PlannedCard {
  readonly type: CardType;
  readonly id: string;
  readonly sourceFile: string;
  readonly model: CardModel;
}

export interface OgManifestCard {
  readonly id: string;
  readonly type: CardType;
  readonly canonical_id: string;
  readonly path: string;
  readonly sha256: string;
  readonly bytes: number;
  readonly width: 1200;
  readonly height: 630;
  readonly source_file: string;
  readonly as_of_month: string;
  readonly license: string;
}

export interface OgManifest {
  readonly schema_version: "1.0.0";
  readonly generator: "og-gen";
  readonly renderer_version: string;
  readonly generated_at_utc: string;
  readonly input: {
    readonly source: string;
    readonly snapshot: string;
  };
  readonly cards: readonly OgManifestCard[];
  readonly total_bytes: number;
}

export interface OgCacheEntry {
  readonly input_hash: string;
  readonly sha256: string;
  readonly bytes: number;
  readonly path: string;
}

export interface OgCacheFile {
  readonly version: 1;
  readonly renderer_version: string;
  readonly entries: Readonly<Record<string, OgCacheEntry>>;
}

export interface GenerateOgOptions {
  readonly inputDir: string;
  readonly outDir: string;
  readonly cachePath?: string;
  readonly force?: boolean;
  readonly rendererVersion?: string;
}

export interface GenerateOgResult {
  readonly outDir: string;
  readonly manifestPath: string;
  readonly cards: readonly OgManifestCard[];
  readonly rendered: number;
  readonly skipped: number;
}

export interface GenerateReleaseNotesOptions {
  readonly inputDir: string;
  readonly notesPath: string;
  readonly siteUrl?: string;
}

export interface GenerateReleaseNotesResult {
  readonly notesPath: string;
  readonly sha256: string;
  readonly bytes: number;
  readonly outlierCount: number;
  readonly warningCount: number;
}

export interface ReleaseNotesBuildOptions {
  readonly siteUrl: string;
  readonly source: string;
}

/**
 * Minimal satori element shape. Satori accepts React-like `{ type, props }`
 * objects; keeping the shape local avoids a React runtime dependency.
 */
export interface VNode {
  readonly type: string;
  readonly props: Record<string, unknown>;
}
