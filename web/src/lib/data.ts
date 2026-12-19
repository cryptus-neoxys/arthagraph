import { existsSync, readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import type {
  DivergenceCardData,
  LicenseId,
  ReleaseManifest,
  SearchIndexFile,
  SectorFlowPoint,
} from "@arthagraph/contracts";
import { isWorldPartner, partnerCode, partnerName } from "./partners";
import { weightedImportUnitPrice } from "./trade-price";
import type {
  AmfiFundFlowPoint,
  EntityRecord,
  FreshnessSummary,
  HsnPartnerRecord,
  HsnRecord,
  PartnerSummary,
  ReleaseLinks,
  SearchEntry,
  SearchIndexPayload,
  SectorRecord,
  SectorTradeHsn,
} from "./types";

const DEFAULT_DATA_DIR = "../contracts/fixtures/api/v1";

let cachedDataDir: string | null = null;
const jsonCache = new Map<string, unknown>();

export class MissingSliceError extends Error {
  constructor(relativePath: string, dataDir: string) {
    super(
      `Missing data slice "${relativePath}" under ${dataDir}. ` +
        "This is a build error: run the pipeline or point PUBLIC_DATA_DIR at a complete release.",
    );
    this.name = "MissingSliceError";
  }
}

export function dataDir(): string {
  if (cachedDataDir) return cachedDataDir;
  const configured = process.env.PUBLIC_DATA_DIR?.trim();
  if (configured) {
    cachedDataDir = path.isAbsolute(configured)
      ? configured
      : path.resolve(process.cwd(), configured);
    return cachedDataDir;
  }
  const candidates = [
    path.resolve(process.cwd(), DEFAULT_DATA_DIR),
    path.resolve(process.cwd(), "contracts/fixtures/api/v1"),
  ];
  cachedDataDir = candidates.find((candidate) => existsSync(candidate)) ?? candidates[0];
  return cachedDataDir;
}

function readJson<T>(relativePath: string): T {
  const absolute = path.join(dataDir(), relativePath);
  if (!existsSync(absolute)) throw new MissingSliceError(relativePath, dataDir());
  const cached = jsonCache.get(absolute);
  if (cached !== undefined) return cached as T;
  const parsed = JSON.parse(readFileSync(absolute, "utf8")) as T;
  jsonCache.set(absolute, parsed);
  return parsed;
}

function listJsonStems(relativeDir: string, optional = false): string[] {
  const absolute = path.join(dataDir(), relativeDir);
  if (!existsSync(absolute)) {
    if (optional) return [];
    throw new Error(`Missing slice directory "${relativeDir}" under ${dataDir()}.`);
  }
  return readdirSync(absolute)
    .filter((file) => file.endsWith(".json"))
    .map((file) => file.slice(0, -".json".length))
    .sort();
}

let sectorCache: SectorRecord[] | null = null;
let entityCache: EntityRecord[] | null = null;
let hsnCache: HsnRecord[] | null = null;
let divergenceCache: DivergenceCardData[] | null = null;
let searchCache: SearchIndexPayload | null = null;

export function getSectors(): SectorRecord[] {
  if (!sectorCache) {
    sectorCache = listJsonStems("sectors").map((slug) =>
      readJson<SectorRecord>(`sectors/${slug}.json`),
    );
  }
  return sectorCache;
}

export function getSectorBySlug(slug: string): SectorRecord {
  const sector = getSectors().find((candidate) => candidate.slug === slug);
  if (!sector) throw new MissingSliceError(`sectors/${slug}.json`, dataDir());
  return sector;
}

export function getEntities(): EntityRecord[] {
  if (!entityCache) {
    entityCache = listJsonStems("entities").map((isin) =>
      readJson<EntityRecord>(`entities/${isin}.json`),
    );
  }
  return entityCache;
}

export function getEntityByIsin(isin: string): EntityRecord {
  const wanted = isin.toUpperCase();
  const entity = getEntities().find((candidate) => candidate.isin.toUpperCase() === wanted);
  if (!entity) throw new MissingSliceError(`entities/${wanted}.json`, dataDir());
  return entity;
}

export function getEntityBySlug(slug: string): EntityRecord {
  const entity = getEntities().find((candidate) => candidate.slug === slug);
  if (!entity) throw new MissingSliceError(`entity slug "${slug}"`, dataDir());
  return entity;
}

export function getHsnSlices(): HsnRecord[] {
  if (!hsnCache) {
    hsnCache = listJsonStems("hsn").map((code) => readJson<HsnRecord>(`hsn/${code}.json`));
  }
  return hsnCache;
}

export function getHsnByCode(code: string): HsnRecord {
  const normalized = code.padStart(8, "0");
  const hsn = getHsnSlices().find((candidate) => candidate.hsn_code === normalized);
  if (!hsn) throw new MissingSliceError(`hsn/${normalized}.json`, dataDir());
  return hsn;
}

export function getDivergences(): DivergenceCardData[] {
  if (!divergenceCache) {
    divergenceCache = listJsonStems("divergence", true).map((slug) =>
      readJson<DivergenceCardData>(`divergence/${slug}.json`),
    );
  }
  return divergenceCache;
}

export function getDivergenceBySlug(slug: string): DivergenceCardData {
  const card = getDivergences().find((candidate) => candidate.slug === slug);
  if (!card) throw new MissingSliceError(`divergence/${slug}.json`, dataDir());
  return card;
}

export function getRelease(): ReleaseManifest {
  return readJson<ReleaseManifest>("releases/latest.json");
}

export function getLatestRelease(): ReleaseManifest {
  return getRelease();
}

export function getFreshness(): FreshnessSummary {
  const release = getRelease();
  const sectors = getSectors();
  const latestMonth =
    release.coverage.end_month ||
    sectors.map((sector) => sector.as_of_month).sort((a, b) => b.localeCompare(a, "en"))[0] ||
    "—";
  const statuses = new Set<string>();
  for (const sector of sectors) {
    for (const point of sector.timeseries) {
      if (point.month === latestMonth) statuses.add(point.data_status);
    }
  }
  const passed = release.reconciliation.filter((check) => check.status === "pass").length;
  return {
    release,
    latestMonth,
    latestStatus: statuses.size === 0 ? "—" : [...statuses].sort().join(" / "),
    fileCount: release.files.length,
    jsonGzipBytes: release.total_gzip_bytes,
    reconciliationPassed: passed,
    reconciliationTotal: release.reconciliation.length,
  };
}

export function getReleases(): ReleaseManifest[] {
  const latest = getRelease();
  const dated = listJsonStems("releases")
    .filter((stem) => /^\d{4}-\d{2}-\d{2}$/.test(stem))
    .map((date) => readJson<ReleaseManifest>(`releases/${date}.json`));
  return [latest, ...dated.filter((release) => release.release_id !== latest.release_id)].sort(
    (a, b) => b.snapshot_date.localeCompare(a.snapshot_date),
  );
}

export function getReleaseByDate(date: string): ReleaseManifest {
  const latest = getRelease();
  if (latest.snapshot_date === date) return latest;
  const release = getReleases().find((candidate) => candidate.snapshot_date === date);
  if (!release) throw new MissingSliceError(`releases/${date}.json`, dataDir());
  return release;
}

function canonicalHref(entry: SearchIndexFile["entries"][number]): string {
  if (entry.kind === "entity" && entry.isin) return `/entity/isin/${entry.isin}/`;
  if (entry.kind === "hsn" && entry.hsn_code) return `/trade/hsn/${entry.hsn_code}/`;
  if (entry.kind === "sector") {
    const slug = entry.href.replace(/^\/sectors\//, "").replace(/\/$/, "");
    return `/sector/${slug}/`;
  }
  return entry.href;
}

export function getSearchIndex(): SearchIndexPayload {
  if (!searchCache) {
    const raw = readJson<SearchIndexFile>("search-index.json");
    const entries: SearchEntry[] = raw.entries.map((entry) => ({
      ...entry,
      canonical_href: canonicalHref(entry),
    }));
    searchCache = {
      schema_version: raw.schema_version,
      generated_at_utc: raw.generated_at_utc,
      entries,
    };
  }
  return searchCache;
}

export function getHsnForSector(sector: SectorRecord): HsnRecord[] {
  const codes = new Set(
    getSearchIndex()
      .entries.filter(
        (entry) => entry.kind === "hsn" && entry.sector_ids.includes(sector.sector_id),
      )
      .map((entry) => entry.hsn_code)
      .filter((code): code is string => Boolean(code)),
  );
  return [...codes]
    .map((code) => getHsnByCode(code))
    .sort((a, b) => a.hsn_code.localeCompare(b.hsn_code, "en"));
}

export function getHsnSectorIds(hsn: HsnRecord): string[] {
  const entry = getSearchIndex().entries.find(
    (candidate) => candidate.kind === "hsn" && candidate.hsn_code === hsn.hsn_code,
  );
  if (entry) return [...entry.sector_ids];
  const ids = new Set<string>();
  for (const ref of hsn.top_entities) ids.add(ref.primary_sector_id);
  return [...ids];
}

export function getSectorsForHsn(hsn: HsnRecord): SectorRecord[] {
  const ids = new Set(getHsnSectorIds(hsn));
  return getSectors().filter((sector) => ids.has(sector.sector_id));
}

export function getSectorsForEntity(entity: EntityRecord): SectorRecord[] {
  const ids = new Set(entity.sector_ids);
  return getSectors().filter((sector) => ids.has(sector.sector_id));
}

export function getHsnCodes(): string[] {
  return getHsnSlices().map((hsn) => hsn.hsn_code);
}

export function getEntitiesForHsn(hsn: HsnRecord): EntityRecord[] {
  const linked = hsn.top_entities.map((ref) => getEntityByIsin(ref.isin));
  const seen = new Set(linked.map((entity) => entity.isin));
  const scanned = getEntities().filter(
    (entity) =>
      !seen.has(entity.isin) &&
      (entity.hsn_codes.includes(hsn.hsn_code) ||
        entity.exposures.some((exposure) => exposure.hsn_code === hsn.hsn_code)),
  );
  return [...linked, ...scanned].sort((a, b) => a.display_name.localeCompare(b.display_name, "en"));
}

export function getEntitiesForSector(sector: SectorRecord): EntityRecord[] {
  const direct = sector.top_entities.map((ref) => getEntityByIsin(ref.isin));
  if (direct.length > 0) return direct;
  return getEntities().filter((entity) => entity.sector_ids.includes(sector.sector_id));
}

export function getHsnForEntity(entity: EntityRecord): HsnRecord[] {
  const available = new Set(getHsnSlices().map((hsn) => hsn.hsn_code));
  return entity.hsn_codes.filter((code) => available.has(code)).map((code) => getHsnByCode(code));
}

export function getSectorTradeHsn(sector: SectorRecord): SectorTradeHsn[] {
  return getHsnForSector(sector).map((hsn) => {
    const recent = hsn.timeseries.slice(-12);
    const exportUsdMn = recent.reduce((sum, point) => sum + point.export_value_usd_mn, 0);
    const importUsdMn = recent.reduce((sum, point) => sum + point.import_value_usd_mn, 0);
    return {
      code: hsn.hsn_code,
      description: hsn.description,
      unit_code: hsn.unit_code,
      hs_taxonomy: hsn.hs_taxonomy,
      export_usd_mn: exportUsdMn,
      import_usd_mn: importUsdMn,
      latest_month: recent.at(-1)?.month ?? hsn.as_of_month,
      taxonomy_change: hsn.taxonomy_transitions.length > 0,
    };
  });
}

export function getPartnerSummaries(
  hsn: HsnRecord,
  direction: "export" | "import",
): PartnerSummary[] {
  const groups = new Map<string, PartnerSummary>();
  for (const row of hsn.partners_12m) {
    if (row.flow_direction !== direction) continue;
    const code = partnerCode(row.partner_iso2);
    const world = isWorldPartner(code);
    const key = world ? "WORLD" : code;
    const existing = groups.get(key);
    if (existing) {
      groups.set(key, {
        ...existing,
        valueUsdMn: existing.valueUsdMn + row.value_usd_mn,
        quantity:
          existing.quantity !== null && row.quantity !== null
            ? existing.quantity + row.quantity
            : null,
        sharePct: existing.sharePct + row.share_pct,
      });
    } else {
      groups.set(key, {
        code,
        label: partnerName(code),
        isWorld: world,
        rows: [row],
        valueUsdMn: row.value_usd_mn,
        quantity: row.quantity,
        unitCode: row.unit_code,
        unitPriceUsd:
          row.unit_price_usd ??
          (row.quantity && row.quantity > 0 ? (row.value_usd_mn * 1_000_000) / row.quantity : null),
        sharePct: row.share_pct,
      });
    }
  }

  return [...groups.values()]
    .map((group) => {
      const quantity = group.quantity;
      const unitPrice =
        quantity !== null && quantity > 0
          ? (group.valueUsdMn * 1_000_000) / quantity
          : group.unitPriceUsd;
      return { ...group, unitPriceUsd: unitPrice };
    })
    .sort((a, b) => Number(a.isWorld) - Number(b.isWorld) || b.valueUsdMn - a.valueUsdMn);
}

export interface ChinaImportSummary {
  show: boolean;
  sharePct: number | null;
  landedPriceUsd: number | null;
  averageImportPriceUsd: number | null;
  premiumPct: number | null;
  unitCode: string | null;
  valueUsdMn: number | null;
}

export function getChinaImportSummary(hsn: HsnRecord): ChinaImportSummary {
  const imports = getPartnerSummaries(hsn, "import").filter((partner) => !partner.isWorld);
  const china = imports.find((partner) => partner.code === "CN");
  const average = weightedImportUnitPrice(imports, china?.unitCode ?? hsn.unit_code);
  const landed = china?.unitPriceUsd ?? null;
  return {
    show: Boolean(china),
    sharePct: china?.sharePct ?? null,
    landedPriceUsd: landed,
    averageImportPriceUsd: average,
    premiumPct:
      landed !== null && average !== null && average !== 0
        ? ((landed - average) / average) * 100
        : null,
    unitCode: china?.unitCode ?? hsn.unit_code,
    valueUsdMn: china?.valueUsdMn ?? null,
  };
}

export function getSipSeries(sector: SectorRecord): readonly AmfiFundFlowPoint[] | null {
  return sector.amfi_sip_series ?? sector.sip_series ?? sector.amfi?.sip_series ?? null;
}

export function getAmfiCategories(sector: SectorRecord): readonly AmfiFundFlowPoint[] | null {
  return sector.amfi_category_flows ?? sector.amfi?.category_flows ?? null;
}

export function getLatestPoint(points: readonly SectorFlowPoint[]): SectorFlowPoint | null {
  return points.at(-1) ?? null;
}

export function getCumulativeNet(
  points: readonly SectorFlowPoint[],
  months = 12,
): {
  fpi: number;
  amfi: number;
} {
  const window = points.slice(-months);
  return {
    fpi: window.reduce((sum, point) => sum + (point.fpi_net_inr_cr ?? 0), 0),
    amfi: window.reduce((sum, point) => sum + (point.amfi_net_inr_cr ?? 0), 0),
  };
}

export function getDataStatusCounts(): { final: number; provisional: number; revised: number } {
  const counts = { final: 0, provisional: 0, revised: 0 };
  for (const sector of getSectors()) {
    for (const point of sector.timeseries) counts[point.data_status] += 1;
  }
  return counts;
}

export function getApril2026Transitions(hsn: HsnRecord) {
  return hsn.taxonomy_transitions.filter(
    (transition) => transition.effective_from.slice(0, 7) === "2026-04",
  );
}

export function getUnitSegments(hsn: HsnRecord) {
  const segments: { unitCode: string; from: string; to: string; points: number }[] = [];
  for (const point of hsn.timeseries) {
    const last = segments.at(-1);
    if (!last || last.unitCode !== point.unit_code) {
      segments.push({
        unitCode: point.unit_code,
        from: point.month,
        to: point.month,
        points: 1,
      });
    } else {
      last.to = point.month;
      last.points += 1;
    }
  }
  return segments;
}

export function getEntityTradeSummary(entity: EntityRecord): {
  exportUsdMn: number;
  importUsdMn: number;
  netUsdMn: number;
  months: number;
} {
  const months = new Map<string, { exportUsdMn: number; importUsdMn: number }>();
  for (const point of entity.trade_timeseries) {
    const existing = months.get(point.month) ?? { exportUsdMn: 0, importUsdMn: 0 };
    existing.exportUsdMn += point.export_value_usd_mn;
    existing.importUsdMn += point.import_value_usd_mn;
    months.set(point.month, existing);
  }
  const recent = [...months.entries()]
    .sort(([a], [b]) => a.localeCompare(b, "en"))
    .slice(-12)
    .map(([, value]) => value);
  const exportUsdMn = recent.reduce((sum, month) => sum + month.exportUsdMn, 0);
  const importUsdMn = recent.reduce((sum, month) => sum + month.importUsdMn, 0);
  return {
    exportUsdMn,
    importUsdMn,
    netUsdMn: exportUsdMn - importUsdMn,
    months: recent.length,
  };
}

export function getLicenseSet(...sets: readonly (readonly LicenseId[])[]): LicenseId[] {
  return [...new Set(sets.flat())];
}

export function getHsnPartnersExcludingWorld(
  hsn: HsnRecord,
  direction: "export" | "import",
): HsnPartnerRecord[] {
  return hsn.partners_12m.filter(
    (row) => row.flow_direction === direction && !isWorldPartner(row.partner_iso2),
  );
}

export function sortByPartnerValue(rows: readonly HsnPartnerRecord[]): HsnPartnerRecord[] {
  return [...rows].sort((a, b) => b.value_usd_mn - a.value_usd_mn);
}

export function isChina(partner: { partner_iso2?: string; code?: string }): boolean {
  return partnerCode(partner.partner_iso2 ?? partner.code) === "CN";
}

export function releaseArtifactUrl(relativePath: string, links: ReleaseLinks): string {
  if (relativePath.startsWith("v1/")) {
    return `${links.base}/${relativePath}`;
  }
  return `/api/v1/${relativePath}`;
}

export function getReleaseLinks(release: ReleaseManifest): ReleaseLinks {
  const configured = process.env.PUBLIC_R2_BASE_URL?.trim();
  const root = (
    configured && configured.length > 0
      ? configured
      : "https://pub-0330868ba7d241258cc9e2e95fd51fab.r2.dev"
  ).replace(/\/+$/, "");
  const year = release.coverage.end_month.slice(0, 4);
  return {
    base: root,
    parquet: {
      institutionalFlows: `${root}/v1/fact_institutional_flows/year=${year}/data.parquet`,
      tradeHsn: `${root}/v1/fact_trade_hsn/year=${year}/data.parquet`,
      provenance: `${root}/v1/meta_provenance.parquet`,
    },
    sqlite: `${root}/v1/arthagraph-latest.sqlite`,
    diff: `${root}/v1/diffs/${release.snapshot_date}.ndjson`,
    checksums: `${root}/v1/releases/manifest.json`,
  };
}

// Private local preview only. Never read preview rows from PUBLIC_DATA_DIR.
export function getEnergyAviation() {
  if (!import.meta.env.DEV) return null;
  const root = process.env.ARTHAGRAPH_ACTIVITY_PREVIEW_DIR?.trim();
  if (!root) return null;
  const file = path.resolve(root, "activity/energy-aviation.json");
  if (!existsSync(file)) throw new MissingSliceError("activity/energy-aviation.json", root);
  return JSON.parse(readFileSync(file, "utf8")) as import("./activity").ActivitySlice;
}
