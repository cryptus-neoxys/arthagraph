export interface Preset {
  id: string;
  title: string;
  description: string;
  tag: string;
  sql: string;
}

/**
 * Developer presets. They are deliberately plain DuckDB SQL so the same text
 * can run in the browser engine or in a local `duckdb` CLI after the views in
 * `buildCliCommand()` are created.
 *
 * World totals use the published `partner_iso2 = 'WL'` series, never a sum over
 * partner slices. China comparisons use the `'CN'` partner rows.
 */
export const PRESETS: readonly Preset[] = [
  {
    id: "china-unit-price",
    title: "Top 10 China import unit-price drops YoY",
    description: "Same month last year, matched on hsn_code + unit_code.",
    tag: "CN",
    sql: `-- China import unit prices: latest month vs. the same month last year.
-- The unit_code join blocks YoY comparisons across a unit-code change.
WITH cn AS (
  SELECT
    period_month,
    hsn_code,
    unit_code,
    implied_unit_price_usd
  FROM fact_trade_hsn
  WHERE flow_direction = 'import'
    AND partner_iso2 = 'CN'
    AND implied_unit_price_usd IS NOT NULL
),
latest AS (
  SELECT max(period_month) AS period_month FROM cn
)
SELECT
  cur.hsn_code,
  cur.unit_code,
  prev.period_month AS prior_month,
  cur.period_month AS latest_month,
  round(prev.implied_unit_price_usd, 4) AS prior_usd,
  round(cur.implied_unit_price_usd, 4) AS latest_usd,
  round(
    100 * (cur.implied_unit_price_usd - prev.implied_unit_price_usd)
        / prev.implied_unit_price_usd,
    2
  ) AS pct_change
FROM cn AS cur
JOIN latest USING (period_month)
JOIN cn AS prev
  ON prev.hsn_code = cur.hsn_code
 AND prev.unit_code = cur.unit_code
 AND prev.period_month = cur.period_month - INTERVAL 12 MONTH
ORDER BY pct_change ASC
LIMIT 10;`,
  },
  {
    id: "fpi-vs-trade",
    title: "FPI fortnightly sector outflows vs. trade realization",
    description: "NSDL sector flows against published WL world totals.",
    tag: "WL",
    sql: `-- NSDL sector flows against published world trade totals.
-- WL is the published world-total series; never sum partner slices here.
WITH fpi AS (
  SELECT
    date_trunc('month', period_end_date)::DATE AS period_month,
    canonical_sector_id AS sector_id,
    sum(net_flow_inr_cr) AS fpi_net_inr_cr
  FROM fact_institutional_flows
  WHERE source_id = 'nsdl_fpi_sectoral'
    AND cadence IN ('fortnightly', 'monthly')
  GROUP BY ALL
),
world_trade AS (
  SELECT
    period_month,
    sum(CASE WHEN flow_direction = 'export' THEN value_inr_cr ELSE 0 END) AS exports_inr_cr,
    sum(CASE WHEN flow_direction = 'import' THEN value_inr_cr ELSE 0 END) AS imports_inr_cr
  FROM fact_trade_hsn
  WHERE partner_iso2 = 'WL'
  GROUP BY ALL
)
SELECT
  f.period_month,
  f.sector_id,
  round(f.fpi_net_inr_cr, 2) AS fpi_net_inr_cr,
  round(w.exports_inr_cr, 2) AS world_exports_inr_cr,
  round(w.imports_inr_cr, 2) AS world_imports_inr_cr,
  round(w.exports_inr_cr - w.imports_inr_cr, 2) AS trade_balance_inr_cr,
  CASE
    WHEN w.period_month IS NULL THEN 'world total unavailable'
    WHEN f.fpi_net_inr_cr < 0 AND (w.exports_inr_cr - w.imports_inr_cr) < 0 THEN 'outflow + deficit'
    WHEN f.fpi_net_inr_cr < 0 THEN 'outflow, trade cushion'
    WHEN f.fpi_net_inr_cr > 0 THEN 'inflow'
    ELSE 'flat'
  END AS reading
FROM fpi AS f
LEFT JOIN world_trade AS w USING (period_month)
ORDER BY f.period_month DESC, f.fpi_net_inr_cr ASC
LIMIT 24;`,
  },
  {
    id: "itc-hs-2026",
    title: "April 2026 ITC-HS unit transitions",
    description: "2026-03 vs. 2026-04, including the KGM to NOS break.",
    tag: "HS-2026",
    sql: `-- The ITC-HS 2026 edition takes effect on 2026-04-01.
-- Compare March and April by code, never by free-text commodity descriptions.
WITH before AS (
  SELECT
    hsn_code,
    string_agg(DISTINCT unit_code, '/' ORDER BY unit_code) AS unit_codes,
    sum(value_usd_mn) AS value_usd_mn
  FROM fact_trade_hsn
  WHERE period_month = DATE '2026-03-01'
  GROUP BY hsn_code
),
after AS (
  SELECT
    hsn_code,
    string_agg(DISTINCT unit_code, '/' ORDER BY unit_code) AS unit_codes,
    sum(value_usd_mn) AS value_usd_mn
  FROM fact_trade_hsn
  WHERE period_month = DATE '2026-04-01'
  GROUP BY hsn_code
)
SELECT
  coalesce(a.hsn_code, b.hsn_code) AS hsn_code,
  b.unit_codes AS unit_before,
  a.unit_codes AS unit_after,
  CASE
    WHEN b.hsn_code IS NULL THEN 'introduced'
    WHEN a.hsn_code IS NULL THEN 'retired'
    WHEN a.unit_codes <> b.unit_codes THEN 'unit_change'
    ELSE 'taxonomy_only'
  END AS transition,
  round(b.value_usd_mn, 2) AS value_before_usd_mn,
  round(a.value_usd_mn, 2) AS value_after_usd_mn
FROM after AS a
FULL OUTER JOIN before AS b USING (hsn_code)
WHERE b.hsn_code IS NULL
   OR a.hsn_code IS NULL
   OR a.unit_codes <> b.unit_codes
ORDER BY transition, hsn_code;`,
  },
  {
    id: "amfi-summary",
    title: "AMFI macro flow summary",
    description: "Monthly equity flows and AUM by sector, newest first.",
    tag: "AMFI",
    sql: `-- AMFI monthly equity flows by sector, with each month's flow share.
WITH amfi AS (
  SELECT
    date_trunc('month', period_end_date)::DATE AS month,
    canonical_sector_id,
    instrument_class,
    sum(net_flow_inr_cr) AS net_flow_inr_cr,
    sum(auc_or_aum_inr_cr) AS aum_inr_cr
  FROM fact_institutional_flows
  WHERE source_id = 'amfi_monthly'
    AND instrument_class = 'equity'
  GROUP BY ALL
)
SELECT
  strftime(month, '%Y-%m') AS month,
  canonical_sector_id,
  instrument_class,
  round(net_flow_inr_cr, 2) AS net_flow_inr_cr,
  round(aum_inr_cr, 2) AS aum_inr_cr,
  round(
    100 * net_flow_inr_cr / nullif(sum(net_flow_inr_cr) OVER (PARTITION BY month), 0),
    2
  ) AS flow_share_pct
FROM amfi
ORDER BY month DESC, net_flow_inr_cr DESC
LIMIT 24;`,
  },
  {
    id: "provenance-audit",
    title: "Audit provenance checksums",
    description: "Every provenance record and the fact rows that cite it.",
    tag: "AUDIT",
    sql: `-- Join each provenance record to the fact rows that cite it.
-- sha256_valid checks the published hex digest shape: 64 lowercase hex chars.
WITH trade_refs AS (
  SELECT _provenance_id AS provenance_id, count(*) AS trade_rows
  FROM fact_trade_hsn
  GROUP BY ALL
),
flow_refs AS (
  SELECT _provenance_id AS provenance_id, count(*) AS flow_rows
  FROM fact_institutional_flows
  GROUP BY ALL
)
SELECT
  p.provenance_id,
  p.source_authority,
  p.license_spdx_or_id AS license,
  p.confidence_flag,
  p.upstream_updated_date,
  coalesce(t.trade_rows, 0) AS trade_rows,
  coalesce(f.flow_rows, 0) AS flow_rows,
  regexp_matches(p.raw_payload_sha256, '^[0-9a-f]{64}$') AS sha256_valid,
  left(p.raw_payload_sha256, 16) || '...' AS sha256_prefix
FROM meta_provenance AS p
LEFT JOIN trade_refs AS t USING (provenance_id)
LEFT JOIN flow_refs AS f USING (provenance_id)
ORDER BY p.source_authority, p.provenance_id
LIMIT 200;`,
  },
] as const;

export const DEFAULT_PRESET = PRESETS[0];
