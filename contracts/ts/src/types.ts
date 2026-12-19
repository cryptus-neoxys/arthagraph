/**
 * Public data contracts shared by the ArthaGraph web app, MCP server, and
 * generated static JSON slices. These interfaces mirror the Python contracts
 * and the JSON under `contracts/jsonschema/`.
 */

export type LicenseId =
  | "DGCA-Website-Attributed-Reuse"
  | "GODL-India"
  | "Upstream-Attributed-NonCommercial-Research";

export type SchemaVersion = "1.0.0";

export type DataStatus = "final" | "provisional" | "revised";

export type FlowDirection = "export" | "import";

export type HsTaxonomy = "itc_hs_2017" | "itc_hs_2022" | "itc_hs_2026";

export type UnitCode =
  | "KGM"
  | "NOS"
  | "LTR"
  | "MTR"
  | "SQM"
  | "GRM"
  | "TNE"
  | "DOZ"
  | "SET"
  | "UNT"
  | "MLT";

export type ConcordanceChange =
  | "unchanged"
  | "split"
  | "merged"
  | "renumbered"
  | "unit_change"
  | "retired"
  | "introduced";

export type ListingStatus = "listed" | "delisted" | "unlisted";

export type ExposureRole =
  | "manufacturer"
  | "exporter"
  | "importer"
  | "import_competing"
  | "user_industry"
  | "proxy";

export interface SectorFlowPoint {
  month: string;
  fpi_net_inr_cr: number | null;
  amfi_net_inr_cr: number | null;
  fpi_auc_inr_cr: number | null;
  amfi_aum_inr_cr: number | null;
  data_status: DataStatus;
}

export interface SectorMetrics {
  fpi_net_12m_inr_cr: number;
  amfi_net_12m_inr_cr: number;
  fpi_auc_latest_inr_cr: number | null;
  amfi_aum_latest_inr_cr: number | null;
  trade_export_12m_usd_mn: number;
  trade_import_12m_usd_mn: number;
  yoy_export_pct: number | null;
  yoy_import_pct: number | null;
  china_import_share_pct: number | null;
  entity_count: number;
  hsn_count: number;
}

export interface EntityRef {
  entity_id: string;
  display_name: string;
  isin: string;
  slug: string;
  primary_sector_id: string;
}

export interface DivergencePoint {
  month: string;
  fpi_net_inr_cr: number;
  domestic_net_inr_cr: number;
}

export interface DivergenceCardData {
  schema_version: SchemaVersion;
  generated_at_utc: string;
  sector_id: string;
  sector_name: string;
  slug: string;
  as_of_month: string;
  window_months: number;
  fpi_net_inr_cr: number;
  domestic_net_inr_cr: number;
  absorption_ratio: number | null;
  fpi_direction: "inflow" | "outflow";
  headline: string;
  subhead: string;
  monthly: readonly DivergencePoint[];
  source_note: string;
  license: LicenseId;
}

export interface SectorSlice {
  schema_version: SchemaVersion;
  generated_at_utc: string;
  sector_id: string;
  slug: string;
  canonical_name: string;
  description: string;
  parent_sector_id: string | null;
  as_of_month: string;
  coverage_months: number;
  metrics: SectorMetrics;
  timeseries: readonly SectorFlowPoint[];
  top_entities: readonly EntityRef[];
  divergence: DivergenceCardData | null;
  provenance_ids: readonly string[];
  licenses: readonly LicenseId[];
  notes: readonly string[];
}

export interface EntityHsnExposure {
  hsn_code: string;
  hs_taxonomy: HsTaxonomy;
  exposure_role: ExposureRole;
  evidence_url: string;
  confidence: number;
}

export interface EntityTradePoint {
  month: string;
  hsn_code: string;
  export_value_usd_mn: number;
  import_value_usd_mn: number;
  net_balance_usd_mn: number;
}

export interface EntitySlice {
  schema_version: SchemaVersion;
  generated_at_utc: string;
  entity_id: string;
  isin: string;
  legal_name: string;
  display_name: string;
  slug: string;
  sector_ids: readonly string[];
  hsn_codes: readonly string[];
  listing_status: ListingStatus;
  aliases: readonly string[];
  exposures: readonly EntityHsnExposure[];
  trade_timeseries: readonly EntityTradePoint[];
  provenance_ids: readonly string[];
  licenses: readonly LicenseId[];
  notes: readonly string[];
}

export interface HsnTradePoint {
  month: string;
  hs_taxonomy: HsTaxonomy;
  export_value_usd_mn: number;
  import_value_usd_mn: number;
  export_quantity: number | null;
  import_quantity: number | null;
  unit_code: UnitCode;
  export_unit_price_usd: number | null;
  import_unit_price_usd: number | null;
  yoy_export_pct: number | null;
  yoy_import_pct: number | null;
  comparable_yoy: boolean;
}

export interface HsnPartnerRow {
  partner_iso2: string;
  flow_direction: FlowDirection;
  value_usd_mn: number;
  share_pct: number;
  quantity: number | null;
  unit_code: UnitCode;
  unit_price_usd: number | null;
}

export interface HsnTaxonomyTransition {
  effective_from: string;
  from_taxonomy: HsTaxonomy;
  to_taxonomy: HsTaxonomy;
  change_type: ConcordanceChange;
  predecessor_codes: readonly string[];
  successor_codes: readonly string[];
  unit_code_changed: boolean;
  notes: string;
}

export interface HsnSlice {
  schema_version: SchemaVersion;
  generated_at_utc: string;
  hsn_code: string;
  hs_taxonomy: HsTaxonomy;
  description: string;
  chapter: string;
  unit_code: UnitCode;
  as_of_month: string;
  coverage_months: number;
  timeseries: readonly HsnTradePoint[];
  partners_12m: readonly HsnPartnerRow[];
  top_entities: readonly EntityRef[];
  taxonomy_transitions: readonly HsnTaxonomyTransition[];
  provenance_ids: readonly string[];
  licenses: readonly LicenseId[];
  notes: readonly string[];
}

export interface ReleaseFile {
  path: string;
  sha256: string;
  bytes: number;
  gzip_bytes: number;
  schema_name: string;
  records: number;
}

export interface ReleaseCoverage {
  start_month: string;
  end_month: string;
  month_count: number;
  source_ids: readonly string[];
}

export interface ReconciliationCheck {
  dataset: string;
  published_total_usd_mn: number;
  computed_total_usd_mn: number;
  delta_pct: number;
  status: "pass" | "warn" | "fail";
}

export interface ReleaseManifest {
  schema_version: SchemaVersion;
  release_id: string;
  snapshot_date: string;
  generated_at_utc: string;
  pipeline_git_sha: string;
  api_base_path: "/api/v1";
  coverage: ReleaseCoverage;
  files: readonly ReleaseFile[];
  reconciliation: readonly ReconciliationCheck[];
  licenses: readonly LicenseId[];
  checksum_algorithm: "sha256";
  total_gzip_bytes: number;
  notes: readonly string[];
}

export interface SearchIndexEntry {
  id: string;
  kind: "sector" | "entity" | "hsn";
  label: string;
  subtitle: string;
  href: string;
  keywords: readonly string[];
  sector_ids: readonly string[];
  hsn_code: string | null;
  isin: string | null;
}

export interface SearchIndexFile {
  schema_version: SchemaVersion;
  generated_at_utc: string;
  entries: readonly SearchIndexEntry[];
}
