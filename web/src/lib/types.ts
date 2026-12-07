import type {
  DivergenceCardData,
  EntitySlice,
  HsnPartnerRow,
  HsnSlice,
  ReleaseManifest,
  SearchIndexEntry,
  SectorFlowPoint,
  SectorSlice,
} from "@arthagraph/contracts";

/**
 * Web-only widening of the frozen public contracts.
 *
 * The contracts are immutable in this worktree, but upstream slices may carry
 * optional fields before the next contract revision. The site reads them
 * defensively and never invents a value when they are absent.
 */

export interface AmfiFundFlowPoint {
  month: string;
  sip_inflow_inr_cr?: number | null;
  equity_net_inr_cr?: number | null;
  hybrid_net_inr_cr?: number | null;
  sectoral_net_inr_cr?: number | null;
}

export interface AmfiDetail {
  sip_series?: readonly AmfiFundFlowPoint[] | null;
  category_flows?: readonly AmfiFundFlowPoint[] | null;
}

/** Sector slices may carry an optional AMFI detail block without a contract bump. */
export type SectorRecord = SectorSlice & {
  amfi?: AmfiDetail | null;
  amfi_sip_series?: readonly AmfiFundFlowPoint[] | null;
  amfi_category_flows?: readonly AmfiFundFlowPoint[] | null;
  sip_series?: readonly AmfiFundFlowPoint[] | null;
};

/** CIN and LEI are nullable until a registry row has been human-verified. */
export type EntityRecord = EntitySlice & {
  cin?: string | null;
  lei?: string | null;
};

export type HsnPartnerRecord = HsnPartnerRow & {
  /** "WL" and "ALL" are both upstream world-total markers. */
  partner_iso2: string;
};

export type HsnRecord = Omit<HsnSlice, "partners_12m"> & {
  partners_12m: readonly HsnPartnerRecord[];
};

export type { DivergenceCardData, ReleaseManifest, SearchIndexEntry, SectorFlowPoint };

export interface SearchEntry extends SearchIndexEntry {
  /** Canonical in-site href after legacy-route normalisation. */
  canonical_href: string;
}

export interface SearchIndexPayload {
  schema_version: "1.0.0";
  generated_at_utc: string;
  entries: readonly SearchEntry[];
}

export interface PartnerSummary {
  code: string;
  label: string;
  isWorld: boolean;
  rows: readonly HsnPartnerRecord[];
  valueUsdMn: number;
  quantity: number | null;
  unitCode: string | null;
  unitPriceUsd: number | null;
  sharePct: number;
}

export interface SectorTradeHsn {
  code: string;
  description: string;
  unit_code: string;
  hs_taxonomy: string;
  export_usd_mn: number;
  import_usd_mn: number;
  latest_month: string;
  taxonomy_change: boolean;
}

export interface ReleaseLinks {
  base: string;
  parquet: {
    institutionalFlows: string;
    tradeHsn: string;
    provenance: string;
  };
  sqlite: string;
  diff: string;
  checksums: string;
}

export interface FreshnessSummary {
  release: ReleaseManifest;
  latestMonth: string;
  latestStatus: string;
  fileCount: number;
  jsonGzipBytes: number;
  reconciliationPassed: number;
  reconciliationTotal: number;
}
