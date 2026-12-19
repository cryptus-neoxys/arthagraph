import { existsSync, readdirSync, readFileSync } from "node:fs";
import { basename, join } from "node:path";
import type {
  DivergenceCardData,
  EntitySlice,
  FlowDirection,
  HsnSlice,
  HsnTaxonomyTransition,
  ReleaseManifest,
  SectorFlowPoint,
  SectorMetrics,
  SectorSlice,
} from "@arthagraph/contracts";
import { compareStrings, parseMonth } from "./format.js";
import { sourceLabel, toPosixPath } from "./paths.js";

export interface SourceSlice<T> {
  readonly data: T;
  readonly file: string;
  readonly relativePath: string;
}

export interface SectorMetricsExtras extends SectorMetrics {
  readonly amfi_sip_12m_inr_cr?: number | null;
  readonly amfi_sip_latest_inr_cr?: number | null;
  readonly amfi_equity_net_12m_inr_cr?: number | null;
  readonly amfi_sectoral_net_12m_inr_cr?: number | null;
}

export interface SectorFlowPointExtras extends SectorFlowPoint {
  readonly amfi_sip_inr_cr?: number | null;
}

export type SectorSliceExtras = Omit<SectorSlice, "metrics" | "timeseries"> & {
  readonly metrics: SectorMetricsExtras;
  readonly timeseries: readonly SectorFlowPointExtras[];
};

export const WORLD_PARTNER_CODES: ReadonlySet<string> = new Set(["WL", "ALL", "WLD", "WORLD"]);

export interface InputBundle {
  readonly root: string;
  readonly source: string;
  readonly sectors: readonly SourceSlice<SectorSlice>[];
  readonly entities: readonly SourceSlice<EntitySlice>[];
  readonly hsn: readonly SourceSlice<HsnSlice>[];
  readonly divergences: readonly SourceSlice<DivergenceCardData>[];
  readonly manifest: SourceSlice<ReleaseManifest> | null;
  readonly driftReport: SourceSlice<unknown> | null;
  /** Fixed data timestamp from the manifest or slices; never a wall clock. */
  readonly snapshot: string;
  readonly snapshotDate: string;
  readonly latestMonth: string;
}

const LICENSE_IDS = new Set([
  "DGCA-Website-Attributed-Reuse",
  "GODL-India",
  "Upstream-Attributed-NonCommercial-Research",
]);
const DATA_STATUSES = new Set(["final", "provisional", "revised"]);
const DIRECTIONS = new Set(["export", "import"]);
const FPI_DIRECTIONS = new Set(["inflow", "outflow"]);

function fail(file: string, message: string): never {
  throw new Error(`${file}: ${message}`);
}

function asRecord(value: unknown, file: string, context: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    fail(file, `${context} must be an object`);
  }
  return value as Record<string, unknown>;
}

function requireString(
  value: Record<string, unknown>,
  key: string,
  file: string,
  context = key,
): string {
  const field = value[key];
  if (typeof field !== "string" || field.length === 0) {
    fail(file, `${context} must be a non-empty string`);
  }
  return field;
}

function requireNumber(value: Record<string, unknown>, key: string, file: string): number {
  const field = value[key];
  if (typeof field !== "number" || !Number.isFinite(field)) {
    fail(file, `${key} must be a finite number`);
  }
  return field;
}

function optionalNumber(value: Record<string, unknown>, key: string): number | null {
  const field = value[key];
  if (field === null || field === undefined) return null;
  if (typeof field !== "number" || !Number.isFinite(field)) {
    return null;
  }
  return field;
}

function requireBoolean(value: Record<string, unknown>, key: string, file: string): boolean {
  const field = value[key];
  if (typeof field !== "boolean") fail(file, `${key} must be a boolean`);
  return field;
}

function requireArray(value: Record<string, unknown>, key: string, file: string): unknown[] {
  const field = value[key];
  if (!Array.isArray(field)) fail(file, `${key} must be an array`);
  return field;
}

function requireStringArray(value: Record<string, unknown>, key: string, file: string): string[] {
  return requireArray(value, key, file).map((entry, index) => {
    if (typeof entry !== "string") fail(file, `${key}[${index}] must be a string`);
    return entry;
  });
}

function requireLicenses(value: Record<string, unknown>, file: string): string[] {
  const licenses = requireStringArray(value, "licenses", file);
  for (const license of licenses) {
    if (!LICENSE_IDS.has(license)) fail(file, `unknown license tag ${JSON.stringify(license)}`);
  }
  if (licenses.length === 0) fail(file, "licenses must not be empty");
  return licenses;
}

function requireMonth(value: Record<string, unknown>, key: string, file: string): string {
  const month = requireString(value, key, file);
  if (parseMonth(month) === null) fail(file, `${key} must be an ISO month, received ${month}`);
  return month;
}

function requireSchemaVersion(value: Record<string, unknown>, file: string): void {
  if (value.schema_version !== "1.0.0") {
    fail(file, `schema_version must be "1.0.0"`);
  }
}

function readJson(file: string): unknown {
  let raw: string;
  try {
    raw = readFileSync(file, "utf8");
  } catch {
    fail(file, "file is missing");
  }
  try {
    return JSON.parse(raw) as unknown;
  } catch (error) {
    const detail = error instanceof Error ? error.message : String(error);
    return fail(file, `invalid JSON (${detail})`);
  }
}

function listJsonFiles(directory: string): string[] {
  if (!existsSync(directory)) return [];
  return readdirSync(directory)
    .filter((entry) => entry.endsWith(".json"))
    .sort(compareStrings)
    .map((entry) => join(directory, entry));
}

function optionalFile(root: string, candidates: readonly string[]): string | null {
  for (const candidate of candidates) {
    const path = join(root, candidate);
    if (existsSync(path)) return path;
  }
  return null;
}

function parseSector(file: string, raw: unknown): SectorSlice {
  const value = asRecord(raw, file, "SectorSlice");
  requireSchemaVersion(value, file);
  requireString(value, "generated_at_utc", file);
  requireString(value, "sector_id", file);
  requireString(value, "slug", file);
  requireString(value, "canonical_name", file);
  requireString(value, "description", file);
  requireMonth(value, "as_of_month", file);
  requireLicenses(value, file);

  const metrics = asRecord(value.metrics, file, "metrics");
  requireNumber(metrics, "fpi_net_12m_inr_cr", file);
  requireNumber(metrics, "amfi_net_12m_inr_cr", file);
  requireNumber(metrics, "trade_export_12m_usd_mn", file);
  requireNumber(metrics, "trade_import_12m_usd_mn", file);
  optionalNumber(metrics, "fpi_auc_latest_inr_cr");
  optionalNumber(metrics, "amfi_aum_latest_inr_cr");
  optionalNumber(metrics, "yoy_export_pct");
  optionalNumber(metrics, "yoy_import_pct");
  optionalNumber(metrics, "china_import_share_pct");
  requireNumber(metrics, "entity_count", file);
  requireNumber(metrics, "hsn_count", file);

  for (const [index, entry] of requireArray(value, "timeseries", file).entries()) {
    const point = asRecord(entry, file, `timeseries[${index}]`);
    requireMonth(point, "month", file);
    optionalNumber(point, "fpi_net_inr_cr");
    optionalNumber(point, "amfi_net_inr_cr");
    optionalNumber(point, "fpi_auc_inr_cr");
    optionalNumber(point, "amfi_aum_inr_cr");
    const status = requireString(point, "data_status", file);
    if (!DATA_STATUSES.has(status)) fail(file, `timeseries[${index}].data_status is invalid`);
  }

  requireArray(value, "top_entities", file);
  requireStringArray(value, "provenance_ids", file);
  requireStringArray(value, "notes", file);
  return value as unknown as SectorSlice;
}

function parseEntity(file: string, raw: unknown): EntitySlice {
  const value = asRecord(raw, file, "EntitySlice");
  requireSchemaVersion(value, file);
  requireString(value, "generated_at_utc", file);
  requireString(value, "entity_id", file);
  requireString(value, "isin", file);
  requireString(value, "legal_name", file);
  requireString(value, "display_name", file);
  requireString(value, "slug", file);
  requireStringArray(value, "sector_ids", file);
  requireStringArray(value, "hsn_codes", file);
  requireStringArray(value, "aliases", file);
  requireString(value, "listing_status", file);
  requireLicenses(value, file);

  for (const [index, entry] of requireArray(value, "exposures", file).entries()) {
    const exposure = asRecord(entry, file, `exposures[${index}]`);
    requireString(exposure, "hsn_code", file);
    requireString(exposure, "hs_taxonomy", file);
    requireString(exposure, "exposure_role", file);
    requireString(exposure, "evidence_url", file);
    requireNumber(exposure, "confidence", file);
  }

  for (const [index, entry] of requireArray(value, "trade_timeseries", file).entries()) {
    const point = asRecord(entry, file, `trade_timeseries[${index}]`);
    requireMonth(point, "month", file);
    const hsnCode = requireString(point, "hsn_code", file);
    if (!/^\d{8}$/.test(hsnCode)) {
      fail(file, `trade_timeseries[${index}].hsn_code must be a zero-padded 8-digit string`);
    }
    requireNumber(point, "export_value_usd_mn", file);
    requireNumber(point, "import_value_usd_mn", file);
    requireNumber(point, "net_balance_usd_mn", file);
  }

  requireStringArray(value, "provenance_ids", file);
  requireStringArray(value, "notes", file);
  return value as unknown as EntitySlice;
}

function parseHsn(file: string, raw: unknown): HsnSlice {
  const value = asRecord(raw, file, "HsnSlice");
  requireSchemaVersion(value, file);
  requireString(value, "generated_at_utc", file);
  const hsnCode = requireString(value, "hsn_code", file);
  if (!/^\d{8}$/.test(hsnCode)) fail(file, "hsn_code must be a zero-padded 8-digit string");
  requireString(value, "hs_taxonomy", file);
  requireString(value, "description", file);
  requireString(value, "chapter", file);
  requireString(value, "unit_code", file);
  requireMonth(value, "as_of_month", file);
  requireLicenses(value, file);

  for (const [index, entry] of requireArray(value, "timeseries", file).entries()) {
    const point = asRecord(entry, file, `timeseries[${index}]`);
    requireMonth(point, "month", file);
    requireString(point, "hs_taxonomy", file);
    requireNumber(point, "export_value_usd_mn", file);
    requireNumber(point, "import_value_usd_mn", file);
    optionalNumber(point, "export_quantity");
    optionalNumber(point, "import_quantity");
    requireString(point, "unit_code", file);
    optionalNumber(point, "export_unit_price_usd");
    optionalNumber(point, "import_unit_price_usd");
    optionalNumber(point, "yoy_export_pct");
    optionalNumber(point, "yoy_import_pct");
    requireBoolean(point, "comparable_yoy", file);
  }

  for (const [index, entry] of requireArray(value, "partners_12m", file).entries()) {
    const partner = asRecord(entry, file, `partners_12m[${index}]`);
    requireString(partner, "partner_iso2", file);
    const direction = requireString(partner, "flow_direction", file);
    if (!DIRECTIONS.has(direction)) fail(file, `partners_12m[${index}].flow_direction is invalid`);
    requireNumber(partner, "value_usd_mn", file);
    requireNumber(partner, "share_pct", file);
    optionalNumber(partner, "quantity");
    requireString(partner, "unit_code", file);
    optionalNumber(partner, "unit_price_usd");
  }

  for (const [index, entry] of requireArray(value, "taxonomy_transitions", file).entries()) {
    const transition = asRecord(entry, file, `taxonomy_transitions[${index}]`);
    requireString(transition, "effective_from", file);
    requireString(transition, "from_taxonomy", file);
    requireString(transition, "to_taxonomy", file);
    requireString(transition, "change_type", file);
    requireStringArray(transition, "predecessor_codes", file);
    requireStringArray(transition, "successor_codes", file);
    requireBoolean(transition, "unit_code_changed", file);
    requireString(transition, "notes", file);
  }

  requireArray(value, "top_entities", file);
  requireStringArray(value, "provenance_ids", file);
  requireStringArray(value, "notes", file);
  return value as unknown as HsnSlice;
}

function parseDivergence(file: string, raw: unknown): DivergenceCardData {
  const value = asRecord(raw, file, "DivergenceCardData");
  requireSchemaVersion(value, file);
  requireString(value, "generated_at_utc", file);
  requireString(value, "sector_id", file);
  requireString(value, "sector_name", file);
  requireString(value, "slug", file);
  requireMonth(value, "as_of_month", file);
  requireNumber(value, "window_months", file);
  requireNumber(value, "fpi_net_inr_cr", file);
  requireNumber(value, "domestic_net_inr_cr", file);
  optionalNumber(value, "absorption_ratio");
  const direction = requireString(value, "fpi_direction", file);
  if (!FPI_DIRECTIONS.has(direction)) fail(file, "fpi_direction must be inflow or outflow");
  requireString(value, "headline", file);
  requireString(value, "subhead", file);
  const license = requireString(value, "license", file);
  if (!LICENSE_IDS.has(license)) fail(file, `unknown license tag ${JSON.stringify(license)}`);
  requireString(value, "source_note", file);
  const monthly = requireArray(value, "monthly", file);
  if (monthly.length === 0) fail(file, "monthly must contain at least one point");
  for (const [index, entry] of monthly.entries()) {
    const point = asRecord(entry, file, `monthly[${index}]`);
    requireMonth(point, "month", file);
    requireNumber(point, "fpi_net_inr_cr", file);
    requireNumber(point, "domestic_net_inr_cr", file);
  }
  return value as unknown as DivergenceCardData;
}

function parseManifest(file: string, raw: unknown): ReleaseManifest {
  const value = asRecord(raw, file, "ReleaseManifest");
  requireSchemaVersion(value, file);
  requireString(value, "release_id", file);
  requireString(value, "snapshot_date", file);
  requireString(value, "generated_at_utc", file);
  requireString(value, "pipeline_git_sha", file);
  if (value.api_base_path !== "/api/v1") fail(file, 'api_base_path must be "/api/v1"');
  requireLicenses(value, file);
  if (value.checksum_algorithm !== "sha256") fail(file, 'checksum_algorithm must be "sha256"');
  requireNumber(value, "total_gzip_bytes", file);
  requireStringArray(value, "notes", file);

  const coverage = asRecord(value.coverage, file, "coverage");
  requireMonth(coverage, "start_month", file);
  requireMonth(coverage, "end_month", file);
  requireNumber(coverage, "month_count", file);
  requireStringArray(coverage, "source_ids", file);

  const files = requireArray(value, "files", file);
  if (files.length === 0) fail(file, "files must not be empty");
  for (const [index, entry] of files.entries()) {
    const fileEntry = asRecord(entry, file, `files[${index}]`);
    requireString(fileEntry, "path", file);
    const sha = requireString(fileEntry, "sha256", file);
    if (!/^[a-f0-9]{64}$/.test(sha))
      fail(file, `files[${index}].sha256 is not a SHA-256 hex digest`);
    requireNumber(fileEntry, "bytes", file);
    requireNumber(fileEntry, "gzip_bytes", file);
    requireString(fileEntry, "schema_name", file);
    requireNumber(fileEntry, "records", file);
  }

  const reconciliation = requireArray(value, "reconciliation", file);
  for (const [index, entry] of reconciliation.entries()) {
    const check = asRecord(entry, file, `reconciliation[${index}]`);
    requireString(check, "dataset", file);
    requireNumber(check, "published_total_usd_mn", file);
    requireNumber(check, "computed_total_usd_mn", file);
    requireNumber(check, "delta_pct", file);
    const status = requireString(check, "status", file);
    if (!new Set(["pass", "warn", "fail"]).has(status)) {
      fail(file, `reconciliation[${index}].status is invalid`);
    }
  }

  return value as unknown as ReleaseManifest;
}

function extractDivergenceEntries(value: unknown, file: string): unknown[] {
  if (Array.isArray(value)) return value;
  const record = asRecord(value, file, "divergence aggregate");
  for (const key of ["cards", "latest", "divergences", "items", "data"]) {
    const candidate = record[key];
    if (Array.isArray(candidate)) return candidate;
  }
  if (record.latest !== null && typeof record.latest === "object") return [record.latest];
  if (typeof record.sector_id === "string" && Array.isArray(record.monthly)) return [record];
  return fail(file, "expected an array of divergence cards or an object with a cards/latest array");
}

function loadSlices<T>(
  root: string,
  directory: string,
  parser: (file: string, raw: unknown) => T,
): SourceSlice<T>[] {
  return listJsonFiles(join(root, directory)).map((file) => ({
    data: parser(file, readJson(file)),
    file,
    relativePath: toPosixPath(`${directory}/${basename(file)}`),
  }));
}

function loadDivergences(root: string): SourceSlice<DivergenceCardData>[] {
  const aggregate = join(root, "divergences", "latest.json");
  if (existsSync(aggregate)) {
    const entries = extractDivergenceEntries(readJson(aggregate), aggregate);
    return entries.map((entry) => ({
      data: parseDivergence(aggregate, entry),
      file: aggregate,
      relativePath: "divergences/latest.json",
    }));
  }

  const files = listJsonFiles(join(root, "divergence"));
  if (files.length > 0) {
    return files.map((file) => ({
      data: parseDivergence(file, readJson(file)),
      file,
      relativePath: toPosixPath(`divergence/${basename(file)}`),
    }));
  }

  return [];
}

function latestMonth(values: readonly string[]): string {
  let latest = "";
  for (const value of values) {
    if (parseMonth(value) !== null && (latest === "" || value > latest)) latest = value;
  }
  return latest;
}

/**
 * Load and validate every input slice once. Divergence input can arrive as the
 * aggregate `divergences/latest.json`, the per-sector `divergence/*.json`, or
 * the `divergence` object embedded in a sector slice.
 */
export function loadInput(inputDir: string): InputBundle {
  const sectors = loadSlices(inputDir, "sectors", parseSector);
  const entities = loadSlices(inputDir, "entities", parseEntity);
  const hsn = loadSlices(inputDir, "hsn", parseHsn);
  let divergences = loadDivergences(inputDir);

  if (divergences.length === 0) {
    divergences = sectors
      .filter((slice) => slice.data.divergence !== null)
      .map((slice) => ({
        data: slice.data.divergence as DivergenceCardData,
        file: slice.file,
        relativePath: slice.relativePath,
      }));
  }

  if (sectors.length + entities.length + hsn.length + divergences.length === 0) {
    throw new Error(
      `No input slices found under ${inputDir}. Expected sectors/, entities/, hsn/, or divergences/.`,
    );
  }

  const manifestPath = optionalFile(inputDir, ["manifest.json", "releases/latest.json"]);
  const manifest =
    manifestPath === null
      ? null
      : {
          data: parseManifest(manifestPath, readJson(manifestPath)),
          file: manifestPath,
          relativePath: toPosixPath(manifestPath.slice(inputDir.length + 1)),
        };

  const driftPath = optionalFile(inputDir, [
    "drift_report.json",
    "drift-report.json",
    "drift/latest.json",
  ]);
  const driftReport =
    driftPath === null
      ? null
      : {
          data: readJson(driftPath),
          file: driftPath,
          relativePath: toPosixPath(driftPath.slice(inputDir.length + 1)),
        };

  const generatedAtValues: string[] = [manifest?.data.generated_at_utc ?? ""];
  for (const slice of sectors) generatedAtValues.push(slice.data.generated_at_utc);
  for (const slice of entities) generatedAtValues.push(slice.data.generated_at_utc);
  for (const slice of hsn) generatedAtValues.push(slice.data.generated_at_utc);
  for (const slice of divergences) generatedAtValues.push(slice.data.generated_at_utc);
  const snapshot = generatedAtValues
    .filter((value) => value.length > 0)
    .sort(compareStrings)
    .at(-1);
  if (snapshot === undefined) {
    throw new Error(`No generated_at_utc value found under ${inputDir}`);
  }

  const asOfMonths = [
    ...sectors.map((slice) => slice.data.as_of_month),
    ...hsn.map((slice) => slice.data.as_of_month),
    ...divergences.map((slice) => slice.data.as_of_month),
    ...(manifest === null ? [] : [manifest.data.coverage.end_month]),
  ];
  const latest = latestMonth(asOfMonths);
  const snapshotDate = manifest?.data.snapshot_date ?? (latest.length > 0 ? latest : snapshot);

  return {
    root: inputDir,
    source: sourceLabel(inputDir),
    sectors,
    entities,
    hsn,
    divergences,
    manifest,
    driftReport,
    snapshot,
    snapshotDate,
    latestMonth: latest.length > 0 ? latest : snapshotDate,
  };
}

export function sectorMetricsExtra(metrics: SectorMetrics, key: string): number | null {
  const record = metrics as unknown as Record<string, unknown>;
  return optionalNumber(record, key);
}

export function hsnTransitionWarnings(slice: HsnSlice): string[] {
  const warnings: string[] = [];
  for (const transition of slice.taxonomy_transitions) {
    if (transition.change_type === "unchanged") continue;
    const unit = transition.unit_code_changed ? "; unit code changed" : "";
    warnings.push(
      `${transition.from_taxonomy} → ${transition.to_taxonomy} (${transition.change_type.replaceAll(
        "_",
        " ",
      )}) effective ${transition.effective_from}${unit}`,
    );
  }
  return warnings;
}

export function hsnUnitCodes(slice: HsnSlice): string[] {
  const units = new Set<string>();
  for (const point of slice.timeseries) units.add(point.unit_code);
  for (const partner of slice.partners_12m) units.add(partner.unit_code);
  return [...units].sort(compareStrings);
}

/** Highest-share non-world partner for a flow direction. */
export function topPartner(
  partners: HsnSlice["partners_12m"],
  direction: FlowDirection = "export",
): HsnSlice["partners_12m"][number] | null {
  const rows = partners
    .filter((row) => row.flow_direction === direction)
    .filter((row) => !WORLD_PARTNER_CODES.has(row.partner_iso2.toUpperCase()))
    .sort((left, right) => {
      if (right.share_pct !== left.share_pct) return right.share_pct - left.share_pct;
      return compareStrings(left.partner_iso2, right.partner_iso2);
    });
  return rows[0] ?? null;
}

export type { HsnTaxonomyTransition };
