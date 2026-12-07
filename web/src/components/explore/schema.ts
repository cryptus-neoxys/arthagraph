export interface RelationInfo {
  name: string;
  source: string;
  grain: string;
  key: string;
  fixtureRows: string;
  license: string;
  columns: readonly string[];
}

/**
 * Frozen Gold relations. Column order mirrors the contract tables so the
 * static schema panel and the browser engine describe the same object.
 */
export const RELATIONS: readonly RelationInfo[] = [
  {
    name: "fact_trade_hsn",
    source: "MoCI TradeStat",
    grain: "month × flow × ITC-HS × partner",
    key: "hs_taxonomy, hsn_code, partner_iso2, period_month, flow_direction",
    fixtureRows: "1,568",
    license: "GODL-India",
    columns: [
      "period_month",
      "flow_direction",
      "hs_taxonomy",
      "hsn_code",
      "partner_iso2",
      "value_usd_mn",
      "value_inr_cr",
      "quantity",
      "unit_code",
      "implied_unit_price_usd",
      "data_status",
      "_provenance_id",
    ],
  },
  {
    name: "fact_institutional_flows",
    source: "NSDL FPI + AMFI monthly",
    grain: "period × source × sector × instrument",
    key: "period_end_date, source_id, canonical_sector_id, instrument_class",
    fixtureRows: "144",
    license: "Upstream-Attributed-NonCommercial-Research",
    columns: [
      "period_end_date",
      "cadence",
      "source_id",
      "canonical_sector_id",
      "instrument_class",
      "net_flow_inr_cr",
      "auc_or_aum_inr_cr",
      "data_status",
      "_provenance_id",
    ],
  },
  {
    name: "meta_provenance",
    source: "All upstream releases",
    grain: "provenance_id",
    key: "provenance_id",
    fixtureRows: "72",
    license: "Per-row license identifier",
    columns: [
      "provenance_id",
      "source_authority",
      "source_portal",
      "license_spdx_or_id",
      "retrieved_at_utc",
      "upstream_updated_date",
      "raw_payload_sha256",
      "parser_git_sha",
      "parser_version",
      "confidence_flag",
    ],
  },
] as const;
