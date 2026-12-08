import { createHash } from "node:crypto";
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { parseArgs } from "node:util";
import type { DivergenceCardData, HsnSlice, ReleaseManifest } from "@arthagraph/contracts";
import {
  hsnTransitionWarnings,
  hsnUnitCodes,
  type InputBundle,
  loadInput,
  type SourceSlice,
  topPartner,
} from "./data.js";
import {
  compareStrings,
  formatGzip,
  formatInrCr,
  formatMonth,
  formatPercent,
  formatRatio,
  formatUsdCompact,
  percentChange,
  truncateText,
} from "./format.js";
import { invocationDir, repoRoot } from "./paths.js";
import type {
  GenerateReleaseNotesOptions,
  GenerateReleaseNotesResult,
  ReleaseNotesBuildOptions,
} from "./types.js";

type RevisionFlag = "F" | "R" | "P";

export interface Outlier {
  readonly rank: number;
  readonly family: "Capital flow" | "Trade";
  readonly title: string;
  readonly canonicalId: string;
  readonly link: string;
  readonly value: string;
  readonly deviation: string;
  readonly why: string;
  readonly shortWhy: string;
  readonly flag: RevisionFlag;
  readonly score: number;
  readonly sourceFile: string;
}

export interface ReleaseNotesArtifact {
  readonly markdown: string;
  readonly outliers: readonly Outlier[];
  readonly warnings: readonly string[];
  readonly xThread: readonly string[];
  readonly linkedin: string;
}

interface OutlierSeed {
  readonly family: Outlier["family"];
  readonly title: string;
  readonly canonicalId: string;
  readonly link: string;
  readonly value: string;
  readonly deviation: string;
  readonly why: string;
  readonly shortWhy: string;
  readonly flag: RevisionFlag;
  readonly score: number;
  readonly sourceFile: string;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function sortedByMonth<T extends { readonly month: string }>(points: readonly T[]): T[] {
  return [...points].sort((left, right) => compareStrings(left.month, right.month));
}

/**
 * Latest value's standard deviation from its own trailing mean. This is a
 * within-series surprise measure, not a cross-unit ranking.
 */
export function latestZScore(values: readonly number[]): number | null {
  if (values.length < 3) return null;
  const latest = values.at(-1);
  if (latest === undefined) return null;
  const prior = values.slice(0, -1);
  const mean = prior.reduce((sum, value) => sum + value, 0) / prior.length;
  const variance =
    prior.reduce((sum, value) => sum + (value - mean) * (value - mean), 0) / prior.length;
  const deviation = Math.sqrt(variance);
  if (!Number.isFinite(deviation)) return null;
  if (deviation === 0) return latest === mean ? 0 : latest > mean ? 3 : -3;
  return (latest - mean) / deviation;
}

function formatDeviation(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return "n/a";
  const sign = value > 0 ? "+" : value < 0 ? "−" : "";
  return `${sign}${Math.abs(value).toFixed(2)}σ`;
}

function zoneFromSlug(slug: string): string {
  return `sectors/${slug}.json`;
}

function latestSectorStatus(bundle: InputBundle, slug: string): RevisionFlag {
  const sector = bundle.sectors.find((entry) => entry.data.slug === slug);
  if (sector === undefined) return "F";
  const latest = sortedByMonth(sector.data.timeseries).at(-1);
  switch (latest?.data_status) {
    case "revised":
      return "R";
    case "provisional":
      return "P";
    default:
      return "F";
  }
}

function flagFromStatus(status: unknown): RevisionFlag | null {
  if (typeof status !== "string") return null;
  const normalized = status.trim().toLowerCase();
  if (normalized === "r" || normalized === "revised" || normalized === "revision") return "R";
  if (normalized === "p" || normalized === "provisional" || normalized === "preliminary")
    return "P";
  if (normalized === "f" || normalized === "final") return "F";
  return null;
}

function revisionMap(raw: unknown): Map<string, RevisionFlag> {
  const map = new Map<string, RevisionFlag>();
  if (!isRecord(raw)) return map;

  const add = (path: unknown, status: unknown): void => {
    if (typeof path !== "string") return;
    const flag = flagFromStatus(status);
    if (flag !== null) map.set(path.replace(/^\.?\//, ""), flag);
  };

  const scan = (value: unknown): void => {
    if (Array.isArray(value)) {
      for (const entry of value) {
        if (!isRecord(entry)) continue;
        add(
          entry.path ?? entry.dataset ?? entry.file,
          entry.status ?? entry.revision ?? entry.revision_flag ?? entry.flag,
        );
      }
      return;
    }
    if (!isRecord(value)) return;
    for (const [path, entry] of Object.entries(value)) {
      if (typeof entry === "string") {
        add(path, entry);
      } else if (isRecord(entry)) {
        add(
          entry.path ?? path,
          entry.status ?? entry.revision ?? entry.revision_flag ?? entry.flag,
        );
      }
    }
  };

  for (const key of ["revisions", "datasets", "files", "drift"]) {
    scan(raw[key]);
  }
  return map;
}

function flagForPath(
  path: string,
  bundle: InputBundle,
  revisions: ReadonlyMap<string, RevisionFlag>,
): RevisionFlag {
  const direct = revisions.get(path);
  if (direct !== undefined) return direct;
  const sectorMatch = /^sectors\/(.+)\.json$/.exec(path);
  if (sectorMatch?.[1] !== undefined) return latestSectorStatus(bundle, sectorMatch[1]);
  const divergenceMatch = /^divergences?\/(.+)\.json$/.exec(path);
  if (divergenceMatch?.[1] !== undefined) return latestSectorStatus(bundle, divergenceMatch[1]);
  return "F";
}

function flagLabel(flag: RevisionFlag): string {
  return `(${flag})`;
}

function capitalOutliers(
  bundle: InputBundle,
  siteUrl: string,
  revisions: ReadonlyMap<string, RevisionFlag>,
): OutlierSeed[] {
  return bundle.divergences.map((source: SourceSlice<DivergenceCardData>) => {
    const card = source.data;
    const monthly = sortedByMonth(card.monthly);
    const latest = monthly.at(-1);
    const fpiSeries = monthly.map((point) => point.fpi_net_inr_cr);
    const domesticSeries = monthly.map((point) => point.domestic_net_inr_cr);
    const fpiZ = latestZScore(fpiSeries);
    const domesticZ = latestZScore(domesticSeries);
    const marketWide = card.sector_id === "sec:total-market-equity";
    // Sector cards share one market-wide domestic series, so ranking them on
    // that series would duplicate the same outlier. Rank sector cards on FPI.
    const useFpi = marketWide ? Math.abs(fpiZ ?? 0) >= Math.abs(domesticZ ?? 0) : true;
    const z = useFpi ? fpiZ : domesticZ;
    const value = useFpi
      ? (latest?.fpi_net_inr_cr ?? card.fpi_net_inr_cr)
      : (latest?.domestic_net_inr_cr ?? card.domestic_net_inr_cr);
    const label = useFpi ? "FPI flow" : "AMFI market-wide equity flow";
    const direction = card.fpi_direction === "inflow" ? "inflow" : "outflow";
    const why = marketWide
      ? `${label} ${formatInrCr(value, true)} in the latest month against a ` +
        `${card.window_months}-month total NSDL FPI equity net of ` +
        `${formatInrCr(card.fpi_net_inr_cr, true)} and AMFI market-wide equity ` +
        `${formatInrCr(card.domestic_net_inr_cr, true)}. Exact absorption ` +
        `${formatRatio(card.absorption_ratio)}.`
      : `${label} ${formatInrCr(value, true)} in the latest month against a ` +
        `${card.window_months}-month sector FPI net of ${formatInrCr(card.fpi_net_inr_cr, true)} ` +
        `and AMFI market-wide equity ${formatInrCr(card.domestic_net_inr_cr, true)}. ` +
        "No sector absorption ratio is claimed.";
    const shortWhy = marketWide
      ? `Total NSDL FPI equity ${formatInrCr(card.fpi_net_inr_cr, true)} vs market-wide ` +
        `AMFI equity ${formatInrCr(card.domestic_net_inr_cr, true)}; exact absorption ` +
        `${formatRatio(card.absorption_ratio)}.`
      : `Sector FPI ${formatInrCr(card.fpi_net_inr_cr, true)} vs market-wide AMFI equity ` +
        `${formatInrCr(card.domestic_net_inr_cr, true)}; no sector absorption ratio.`;

    return {
      family: "Capital flow",
      title: `${card.sector_name} · FPI ${direction}`,
      canonicalId: card.sector_id,
      link: marketWide ? `${siteUrl}/#divergences` : `${siteUrl}/sectors/${card.slug}/#divergence`,
      value: formatInrCr(value, true),
      deviation: formatDeviation(z),
      why,
      shortWhy,
      flag: flagForPath(zoneFromSlug(card.slug), bundle, revisions),
      score: Math.abs(z ?? 0),
      sourceFile: source.relativePath,
    };
  });
}

function hsnOutliers(
  bundle: InputBundle,
  siteUrl: string,
  revisions: ReadonlyMap<string, RevisionFlag>,
): OutlierSeed[] {
  return bundle.hsn.map((source: SourceSlice<HsnSlice>) => {
    const slice = source.data;
    const points = sortedByMonth(slice.timeseries);
    const latest = points.at(-1);
    const latestNet =
      latest === undefined ? 0 : latest.export_value_usd_mn - latest.import_value_usd_mn;
    const z = latestZScore(
      points.map((point) => point.export_value_usd_mn - point.import_value_usd_mn),
    );
    const partner =
      topPartner(slice.partners_12m, "export") ?? topPartner(slice.partners_12m, "import");
    const partnerText =
      partner === null
        ? "no partner concentration"
        : `top export partner ${partner.partner_iso2.toUpperCase()} at ${partner.share_pct.toFixed(1)}%`;
    const side = latestNet < 0 ? "deficit" : "surplus";
    const why =
      `Net ${side} of ${formatUsdCompact(Math.abs(latestNet))} in the latest month. ` +
      `Exports ${formatUsdCompact(latest?.export_value_usd_mn ?? 0)} against imports ` +
      `${formatUsdCompact(latest?.import_value_usd_mn ?? 0)}; ${partnerText}; unit ${slice.unit_code}.`;
    const shortWhy =
      `Exports ${formatUsdCompact(latest?.export_value_usd_mn ?? 0)} vs imports ` +
      `${formatUsdCompact(latest?.import_value_usd_mn ?? 0)}; ${partnerText}.`;

    return {
      family: "Trade",
      title: `HSN ${slice.hsn_code} · trade ${side}`,
      canonicalId: `hsn:${slice.hsn_code}`,
      link: `${siteUrl}/trade/hsn/${slice.hsn_code}/`,
      value: formatUsdCompact(latestNet),
      deviation: formatDeviation(z),
      why,
      shortWhy,
      flag: flagForPath(source.relativePath, bundle, revisions),
      score: Math.abs(z ?? 0),
      sourceFile: source.relativePath,
    };
  });
}

function rankSeeds(seeds: readonly OutlierSeed[]): OutlierSeed[] {
  return [...seeds].sort((left, right) => {
    if (right.score !== left.score) return right.score - left.score;
    return compareStrings(left.canonicalId, right.canonicalId);
  });
}

/**
 * Pick three capital-flow and two trade outliers so both families are present,
 * then rank the five by their within-series deviation.
 */
export function selectOutliers(bundle: InputBundle, siteUrl: string): readonly Outlier[] {
  const revisions = revisionMap(bundle.driftReport?.data ?? null);
  const capital = rankSeeds(capitalOutliers(bundle, siteUrl, revisions));
  const trade = rankSeeds(hsnOutliers(bundle, siteUrl, revisions));
  const selected: OutlierSeed[] = [...capital.slice(0, 3), ...trade.slice(0, 2)];
  const selectedIds = new Set(selected.map((seed) => `${seed.family}/${seed.canonicalId}`));
  const rest = rankSeeds([...capital, ...trade]).filter(
    (seed) => !selectedIds.has(`${seed.family}/${seed.canonicalId}`),
  );
  for (const seed of rest) {
    if (selected.length >= 5) break;
    selected.push(seed);
  }
  return rankSeeds(selected)
    .slice(0, 5)
    .map((seed, index) => ({ ...seed, rank: index + 1 }));
}

function escapeCell(value: string): string {
  return value.replace(/\|/g, "\\|").replace(/\r?\n/g, " ");
}

function markdownLink(label: string, href: string): string {
  return `[${escapeCell(label)}](${href})`;
}

function driftWarnings(raw: unknown): string[] {
  if (!isRecord(raw)) return [];
  const messages: string[] = [];
  const add = (entry: unknown, prefix?: string): void => {
    if (typeof entry === "string" && entry.trim().length > 0) {
      messages.push(prefix === undefined ? entry.trim() : `${prefix}: ${entry.trim()}`);
      return;
    }
    if (!isRecord(entry)) return;
    const message = entry.message ?? entry.note ?? entry.detail ?? entry.summary;
    if (typeof message === "string" && message.trim().length > 0) {
      const path = entry.path ?? entry.dataset ?? prefix;
      messages.push(path === undefined ? message.trim() : `${String(path)}: ${message.trim()}`);
    }
  };

  for (const key of ["warnings", "taxonomy_warnings", "unit_warnings", "checks", "drift"]) {
    const value = raw[key];
    if (Array.isArray(value)) {
      for (const entry of value) add(entry);
    } else if (typeof value === "string" || isRecord(value)) {
      add(value);
    }
  }
  return messages;
}

function collectWarnings(bundle: InputBundle): string[] {
  const warnings = new Set<string>();
  for (const source of bundle.hsn) {
    const slice = source.data;
    for (const warning of hsnTransitionWarnings(slice)) {
      warnings.add(
        `${source.relativePath}: ${warning}. Year-on-year comparisons across the break are suppressed.`,
      );
    }
    const units = hsnUnitCodes(slice);
    if (units.length > 1) {
      warnings.add(
        `${source.relativePath}: unit code changed within coverage (${units.join(
          " → ",
        )}); YoY comparisons are blocked.`,
      );
    }
    const partnerUnits = [...new Set(slice.partners_12m.map((row) => row.unit_code))].sort(
      compareStrings,
    );
    if (partnerUnits.some((unit) => unit !== slice.unit_code)) {
      warnings.add(
        `${source.relativePath}: partner rows carry ${partnerUnits.join(
          ", ",
        )} while the slice unit is ${slice.unit_code}. Do not join quantities across units.`,
      );
    }
  }
  for (const warning of driftWarnings(bundle.driftReport?.data ?? null)) {
    warnings.add(warning);
  }
  return [...warnings].sort(compareStrings);
}

function manifestRows(
  manifest: ReleaseManifest,
  bundle: InputBundle,
  revisions: ReadonlyMap<string, RevisionFlag>,
): string[] {
  const files = [...manifest.files].sort((left, right) => compareStrings(left.path, right.path));
  const rows = files.map((file) => {
    const flag = flagForPath(file.path, bundle, revisions);
    return `| \`${file.path}\` | ${file.schema_name} | ${file.records} | ${formatGzip(
      file.gzip_bytes,
    )} | ${flagLabel(flag)} | \`${file.sha256}\` |`;
  });
  const totalRecords = files.reduce((sum, file) => sum + file.records, 0);
  rows.push(
    `| **Total** | ${files.length} datasets | ${totalRecords} | ${formatGzip(
      manifest.total_gzip_bytes,
    )} | - | - |`,
  );
  return rows;
}

function flagSummary(
  manifest: ReleaseManifest,
  bundle: InputBundle,
  revisions: ReadonlyMap<string, RevisionFlag>,
): string {
  const counts: Record<RevisionFlag, number> = { F: 0, R: 0, P: 0 };
  for (const file of manifest.files) {
    counts[flagForPath(file.path, bundle, revisions)] += 1;
  }
  return `(F) final ${counts.F} · (R) revised ${counts.R} · (P) provisional ${counts.P}`;
}

function reconciliationRows(manifest: ReleaseManifest): string[] {
  if (manifest.reconciliation.length === 0) {
    return ["No reconciliation checks are present in this manifest."];
  }
  return [
    "| Dataset | Published (USD mn) | Computed (USD mn) | Delta | Status |",
    "| --- | ---: | ---: | ---: | --- |",
    ...manifest.reconciliation.map(
      (check) =>
        `| ${escapeCell(check.dataset)} | ${check.published_total_usd_mn.toFixed(
          2,
        )} | ${check.computed_total_usd_mn.toFixed(2)} | ${formatPercent(
          check.delta_pct,
          3,
          true,
        )} | ${check.status} |`,
    ),
  ];
}

function fitPost(body: string, link: string | null, limit = 280): string {
  const suffix = link === null ? "" : ` ${link}`;
  if (body.length + suffix.length <= limit) return `${body}${suffix}`;
  const budget = Math.max(20, limit - suffix.length - 1);
  return `${truncateText(body, budget)}${suffix}`;
}

export function buildXThread(
  outliers: readonly Outlier[],
  manifest: ReleaseManifest,
  siteUrl: string,
): readonly string[] {
  const total = outliers.length + 2;
  const month = formatMonth(manifest.coverage.end_month);
  const hook = fitPost(
    `1/${total} India capital flows and trade, ${month}: ${outliers.length} signals that moved furthest from their own trailing trend. Official NSDL, AMFI and MoCI TradeStat data.`,
    null,
  );
  const posts = outliers.map((outlier, index) =>
    fitPost(
      `${index + 2}/${total} ${outlier.title}: ${outlier.value} (${outlier.deviation}). ${outlier.shortWhy}`,
      outlier.link,
    ),
  );
  const close = fitPost(
    `${total}/${total} Every dataset ships with row counts, revision flags and SHA-256 checksums. Full release:`,
    `${siteUrl}/api/v1/releases/latest.json`,
  );
  return [hook, ...posts, close];
}

export function buildLinkedIn(
  outliers: readonly Outlier[],
  manifest: ReleaseManifest,
  siteUrl: string,
): string {
  const month = formatMonth(manifest.coverage.end_month);
  const lines = [
    `India capital flows and trade, ${month}`,
    "",
    `${outliers.length} signals moved furthest from their own trailing trend in release ${manifest.release_id}.`,
    "",
    ...outliers.map(
      (outlier, index) =>
        `${index + 1}. ${outlier.title}: ${outlier.value} (${outlier.deviation}). ${outlier.shortWhy} ${outlier.link}`,
    ),
    "",
    `Every dataset ships with row counts, revision flags and SHA-256 checksums. Full release: ${siteUrl}/api/v1/releases/latest.json`,
  ];
  return lines.join("\n");
}

export function buildReleaseNotes(
  bundle: InputBundle,
  options: ReleaseNotesBuildOptions,
): ReleaseNotesArtifact {
  if (bundle.manifest === null) {
    throw new Error("Release notes require manifest.json or releases/latest.json");
  }
  const manifest = bundle.manifest.data;
  const siteUrl = options.siteUrl.replace(/\/+$/, "");
  const revisions = revisionMap(bundle.driftReport?.data ?? null);
  const outliers = selectOutliers(bundle, siteUrl);
  const warnings = collectWarnings(bundle);
  const rows = manifestRows(manifest, bundle, revisions);
  const xThread = buildXThread(outliers, manifest, siteUrl);
  const linkedin = buildLinkedIn(outliers, manifest, siteUrl);

  const coverage = manifest.coverage;
  const licenses = manifest.licenses.join(" · ");
  const sourceLine = options.source;
  const capitalCount = outliers.filter((outlier) => outlier.family === "Capital flow").length;
  const tradeCount = outliers.length - capitalCount;
  const totalRecords = manifest.files.reduce((sum, file) => sum + file.records, 0);

  const outlierRows = outliers.map((outlier) => {
    const signal = `${markdownLink(outlier.title, outlier.link)} · \`${outlier.canonicalId}\` ${flagLabel(
      outlier.flag,
    )}`;
    return `| ${outlier.rank} | ${signal} | ${escapeCell(outlier.value)} | ${outlier.deviation} | ${escapeCell(
      outlier.why,
    )} |`;
  });

  const markdown = [
    "# ArthaGraph data release notes",
    "",
    `- **Release** \`${manifest.release_id}\``,
    `- **Snapshot** ${manifest.snapshot_date} · **Generated** ${manifest.generated_at_utc}`,
    `- **Coverage** ${formatMonth(coverage.start_month)} → ${formatMonth(
      coverage.end_month,
    )} (${coverage.month_count} months)`,
    `- **Pipeline** \`${manifest.pipeline_git_sha}\` · **Manifest** \`${bundle.manifest.relativePath}\` · **Checksum** \`${manifest.checksum_algorithm}\``,
    `- **Sources** ${coverage.source_ids.join(", ")}`,
    `- **Licenses** ${licenses}`,
    "",
    "> Generated by `og-gen` from compiled JSON slices. No live portal calls are made during generation.",
    "",
    "## Top 5 capital-flow & trade outliers",
    "",
    `Ranked by the latest month's standardised deviation from its own trailing mean. The table draws ${capitalCount} capital-flow and ${tradeCount} trade ${
      tradeCount === 1 ? "signal" : "signals"
    }; when a family has fewer candidates, the other fills the list. σ scores are comparable within a series, never across unlike units. Flags: \`(F)\` final, \`(R)\` revised, \`(P)\` provisional.`,
    "",
    "| # | Signal | Latest | Deviation | Why it matters |",
    "| ---: | --- | ---: | ---: | --- |",
    ...outlierRows,
    "",
    "## Release integrity",
    "",
    `- **Files** ${manifest.files.length} compiled datasets · **Rows** ${totalRecords} · **Gzip** ${formatGzip(
      manifest.total_gzip_bytes,
    )}`,
    `- **Revision flags** ${flagSummary(manifest, bundle, revisions)}`,
    `- **Reconciliation** ${manifest.reconciliation.length} published-total checks`,
    "",
    ...reconciliationRows(manifest),
    "",
    "## Dataset checksums",
    "",
    "Full SHA-256 digests are emitted by the release manifest. Gzip is the on-wire slice size, not the raw file size.",
    "",
    "| Dataset | Schema | Rows | Gzip | Rev | SHA-256 |",
    "| --- | --- | ---: | ---: | --- | --- |",
    ...rows,
    "",
    "## Taxonomy and unit warnings",
    "",
    warnings.length === 0
      ? "No taxonomy or unit-code warnings in this release."
      : warnings.map((warning) => `- ${warning}`).join("\n"),
    "",
    "## Ready-to-paste thread",
    "",
    "### X",
    "",
    "```text",
    ...xThread,
    "```",
    "",
    "### LinkedIn",
    "",
    "```text",
    linkedin,
    "```",
    "",
    "## Source and license",
    "",
    `Data source: ${sourceLine}. Upstream authorities: NSDL FPI, AMFI monthly, and MoCI TradeStat. License tags: ${licenses}.`,
    "",
    "Every card and dataset is identified by its canonical contract id. Use the permalinks above when citing a number.",
    "",
  ].join("\n");

  return { markdown, outliers, warnings, xThread, linkedin };
}

export async function generateReleaseNotes(
  options: GenerateReleaseNotesOptions,
): Promise<GenerateReleaseNotesResult> {
  const bundle = loadInput(options.inputDir);
  if (bundle.manifest === null) {
    throw new Error(
      `Release notes need manifest.json or releases/latest.json under ${options.inputDir}`,
    );
  }
  const artifact = buildReleaseNotes(bundle, {
    siteUrl: options.siteUrl ?? (process.env.PUBLIC_SITE_URL?.trim() || "https://arthagraph.dev"),
    source: bundle.source,
  });
  mkdirSync(dirname(options.notesPath), { recursive: true });
  const body = Buffer.from(artifact.markdown, "utf8");
  writeFileSync(options.notesPath, body);
  return {
    notesPath: options.notesPath,
    sha256: createHash("sha256").update(body).digest("hex"),
    bytes: body.length,
    outlierCount: artifact.outliers.length,
    warningCount: artifact.warnings.length,
  };
}

function defaultPaths(): { readonly inputDir: string; readonly notesPath: string } {
  const root = repoRoot();
  return {
    inputDir: `${root}/contracts/fixtures/api/v1`,
    notesPath: "RELEASE_NOTES.md",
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
      notes: { type: "string", default: defaults.notesPath },
      site: {
        type: "string",
        default: process.env.PUBLIC_SITE_URL?.trim() || "https://arthagraph.dev",
      },
      help: { type: "boolean", default: false },
    },
    allowPositionals: false,
  });

  if (values.help) {
    process.stdout.write(
      [
        "Usage: pnpm --filter @arthagraph/og-gen generate-release-notes -- [options]",
        "  --input <dir>   Compiled JSON slices (default: contracts/fixtures/api/v1)",
        "  --notes <file>  Markdown output (default: RELEASE_NOTES.md)",
        "  --site <url>    Canonical site origin (default: PUBLIC_SITE_URL or https://arthagraph.dev)",
        "",
      ].join("\n"),
    );
    return;
  }

  const base = invocationDir();
  const result = await generateReleaseNotes({
    inputDir: resolve(base, values.input),
    notesPath: resolve(base, values.notes),
    siteUrl: values.site,
  });
  process.stdout.write(
    `og-gen: ${result.outlierCount} outliers, ${result.warningCount} warnings -> ${result.notesPath} (${result.bytes} bytes, sha256 ${result.sha256})\n`,
  );
}

if (isMain()) {
  main().catch((error: unknown) => {
    const message = error instanceof Error ? error.message : String(error);
    process.stderr.write(`og-gen: ${message}\n`);
    process.exitCode = 1;
  });
}

export { percentChange, truncateText };
