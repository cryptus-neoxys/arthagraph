import type {
  DivergenceCardData,
  DivergencePoint,
  EntitySlice,
  EntityTradePoint,
  HsnSlice,
  HsnTradePoint,
  SectorFlowPoint,
} from "@arthagraph/contracts";
import type { InputBundle, SectorSliceExtras } from "./data.js";
import { topPartner } from "./data.js";
import {
  compareStrings,
  formatCount,
  formatInrCompact,
  formatMonthShort,
  formatRatio,
  formatUsdCompact,
  inrCroreHero,
  monthRange,
  percentChange,
  truncateText,
  usdMillionHero,
} from "./format.js";
import { THEME } from "./theme.js";
import type {
  CardModel,
  ChartModel,
  ChartPoint,
  ChartSeries,
  DeltaPill,
  PlannedCard,
  StatItem,
  Tone,
} from "./types.js";

function byMonth<T extends { month: string }>(left: T, right: T): number {
  return compareStrings(left.month, right.month);
}

function toneFor(value: number): Tone {
  if (value > 0) return "positive";
  if (value < 0) return "negative";
  return "neutral";
}

function lastOf<T>(entries: readonly T[]): T | undefined {
  return entries[entries.length - 1];
}

function previousOf<T>(entries: readonly T[]): T | undefined {
  return entries[entries.length - 2];
}

function lastMonths<T>(entries: readonly T[], count: number): readonly T[] {
  return entries.slice(Math.max(0, entries.length - count));
}

function percentDeltaPill(
  latest: number,
  previous: number,
  period: string,
  subject: string,
): DeltaPill | null {
  const change = percentChange(latest, previous);
  if (change === null) return null;
  const arrow = change > 0 ? "▲" : change < 0 ? "▼" : "■";
  const suffix = subject.length > 0 ? ` ${subject}` : "";
  return {
    text: `${arrow} ${Math.abs(change).toFixed(1)}% ${period}${suffix}`,
    tone: change > 0 ? "positive" : change < 0 ? "negative" : "neutral",
  };
}

function absoluteDeltaPill(
  latest: number,
  previous: number,
  period: string,
  subject: string,
): DeltaPill | null {
  const delta = latest - previous;
  if (!Number.isFinite(delta)) return null;
  const arrow = delta > 0 ? "▲" : delta < 0 ? "▼" : "■";
  return {
    text: `${arrow} ${formatUsdCompact(delta)} ${period} ${subject}`,
    tone: delta > 0 ? "positive" : delta < 0 ? "negative" : "neutral",
  };
}

function stat(label: string, value: string, tone: Tone = "neutral"): StatItem {
  return { label, value, tone };
}

function licenseText(licenses: readonly string[]): string {
  return licenses.length > 0 ? licenses.join(" · ") : "No license tag";
}

function chartBase(
  series: readonly ChartSeries[],
  kind: ChartModel["kind"],
  baseline: ChartModel["baseline"],
  axisLabel: string,
  points: readonly { readonly month: string }[],
): ChartModel {
  const first = points[0];
  const last = lastOf(points);
  return {
    kind,
    baseline,
    series,
    axisLabel,
    monthLabels: points.map((point) => formatMonthShort(point.month)),
    periodLabel:
      first !== undefined && last !== undefined ? monthRange(first.month, last.month) : "—",
  };
}

function emptyChart(axisLabel: string, label = "No comparable monthly series"): ChartModel {
  return {
    kind: "lines",
    baseline: "zero",
    series: [],
    axisLabel,
    monthLabels: [],
    periodLabel: "—",
    emptyLabel: label,
  };
}

function sectorAmfiMetric(slice: SectorSliceExtras): {
  readonly label: string;
  readonly value: number;
} {
  const metrics = slice.metrics;
  if (typeof metrics.amfi_sip_12m_inr_cr === "number") {
    return { label: "AMFI SIP 12M", value: metrics.amfi_sip_12m_inr_cr };
  }
  if (typeof metrics.amfi_equity_net_12m_inr_cr === "number") {
    return { label: "AMFI EQUITY 12M", value: metrics.amfi_equity_net_12m_inr_cr };
  }
  if (typeof metrics.amfi_sectoral_net_12m_inr_cr === "number") {
    return { label: "AMFI SECTORAL 12M", value: metrics.amfi_sectoral_net_12m_inr_cr };
  }
  return { label: "AMFI MKT-WIDE EQ 12M", value: metrics.amfi_net_12m_inr_cr };
}

function sectorChart(points: readonly SectorFlowPoint[]): ChartModel {
  const window = lastMonths(points, 12);
  const paired = window.filter(
    (point) => point.fpi_net_inr_cr !== null && point.amfi_net_inr_cr !== null,
  );
  if (paired.length >= 2) {
    const fpi: ChartPoint[] = paired.map((point) => ({
      month: point.month,
      value: point.fpi_net_inr_cr ?? 0,
    }));
    const amfi: ChartPoint[] = paired.map((point) => ({
      month: point.month,
      value: point.amfi_net_inr_cr ?? 0,
    }));
    return chartBase(
      [
        { label: "FPI NET", color: THEME.sky, values: fpi },
        { label: "AMFI MKT-WIDE EQ", color: THEME.emerald, values: amfi },
      ],
      "lines",
      "zero",
      "MONTHLY NET FLOWS · ₹ CR",
      paired,
    );
  }

  const available = window.filter(
    (point) => point.fpi_net_inr_cr !== null || point.amfi_net_inr_cr !== null,
  );
  if (available.length < 2) return emptyChart("MONTHLY NET FLOWS · ₹ CR");
  const values: ChartPoint[] = available.map((point) => ({
    month: point.month,
    value: point.fpi_net_inr_cr ?? point.amfi_net_inr_cr ?? 0,
  }));
  return chartBase(
    [{ label: "FPI NET", color: THEME.sky, values }],
    "lines",
    "zero",
    "MONTHLY NET FLOWS · ₹ CR",
    available,
  );
}

export function buildSectorCard(slice: SectorSliceExtras): CardModel {
  const points = [...slice.timeseries].sort(byMonth);
  const latest = lastOf(points);
  const previous = previousOf(points);
  const amfi = sectorAmfiMetric(slice);
  const delta =
    latest !== undefined && previous !== undefined
      ? percentDeltaPill(latest.fpi_net_inr_cr ?? 0, previous.fpi_net_inr_cr ?? 0, "MOM", "FPI")
      : null;
  const latestStatus = latest?.data_status ?? "final";
  const warning =
    latestStatus === "revised"
      ? "LATEST PRINT REVISED · CHECK RELEASE FLAG (R)"
      : latestStatus === "provisional"
        ? "LATEST PRINT PROVISIONAL · CHECK RELEASE FLAG (P)"
        : null;

  const hero = inrCroreHero(slice.metrics.fpi_net_12m_inr_cr);

  return {
    type: "sector",
    typeLabel: "SECTOR FLOW",
    id: slice.slug,
    canonicalLabel: "ID",
    canonicalId: slice.sector_id,
    title: slice.canonical_name,
    subtitle: slice.description,
    heroLabel: "FPI NET · 12 MONTHS",
    heroNumber: hero.number,
    heroUnit: hero.unit,
    heroTone: toneFor(slice.metrics.fpi_net_12m_inr_cr),
    delta,
    warning,
    stats: [
      stat(amfi.label, formatInrCompact(amfi.value, true), toneFor(amfi.value)),
      stat("EXPORTS 12M", formatUsdCompact(slice.metrics.trade_export_12m_usd_mn), "neutral"),
      stat(
        "CHINA IMPORT SHARE",
        slice.metrics.china_import_share_pct === null
          ? "n/a"
          : `${slice.metrics.china_import_share_pct.toFixed(1)}%`,
        "neutral",
      ),
    ],
    chart: sectorChart(points),
    source: "NSDL FPI · AMFI monthly · MoCI TradeStat",
    license: licenseText(slice.licenses),
    asOf: slice.as_of_month,
    permalink: `/sectors/${slice.slug}/`,
  };
}

interface EntityMonth {
  readonly month: string;
  readonly exports: number;
  readonly imports: number;
  readonly net: number;
}

function aggregateEntityMonths(points: readonly EntityTradePoint[]): readonly EntityMonth[] {
  const sorted = [...points].sort((left, right) => {
    const monthOrder = compareStrings(left.month, right.month);
    return monthOrder !== 0 ? monthOrder : compareStrings(left.hsn_code, right.hsn_code);
  });
  const months = new Map<string, { exports: number; imports: number; net: number }>();
  for (const point of sorted) {
    const current = months.get(point.month) ?? { exports: 0, imports: 0, net: 0 };
    current.exports += point.export_value_usd_mn;
    current.imports += point.import_value_usd_mn;
    current.net += point.net_balance_usd_mn;
    months.set(point.month, current);
  }
  return [...months.entries()]
    .sort(([left], [right]) => compareStrings(left, right))
    .map(([month, value]) => ({
      month,
      exports: value.exports,
      imports: value.imports,
      net: value.net,
    }));
}

function previousYearMonth(month: string): string {
  const match = /^(\d{4})-(\d{2})/.exec(month);
  if (match === null || match[1] === undefined || match[2] === undefined) return month;
  const year = Number(match[1]) - 1;
  return `${String(year).padStart(4, "0")}-${match[2]}-01`;
}

export function buildEntityCard(slice: EntitySlice): CardModel {
  const months = aggregateEntityMonths(slice.trade_timeseries);
  const latest = lastOf(months);
  const latestWindow = lastMonths(months, 12);
  const exports12m = latestWindow.reduce((sum, month) => sum + month.exports, 0);
  const imports12m = latestWindow.reduce((sum, month) => sum + month.imports, 0);
  const net12m = latestWindow.reduce((sum, month) => sum + month.net, 0);

  let delta: DeltaPill | null = null;
  if (latest !== undefined) {
    const yearAgo = months.find((month) => month.month === previousYearMonth(latest.month));
    const baseline = yearAgo ?? previousOf(months);
    if (baseline !== undefined) {
      delta = absoluteDeltaPill(
        latest.net,
        baseline.net,
        yearAgo === undefined ? "MOM" : "YOY",
        "NET",
      );
    }
  }

  const chartPoints: ChartPoint[] = latestWindow.map((month) => ({
    month: month.month,
    value: month.net,
  }));
  const chart =
    chartPoints.length >= 2
      ? chartBase(
          [
            {
              label: "NET BALANCE",
              color: THEME.sky,
              values: chartPoints,
              signedColors: { positive: THEME.emerald, negative: THEME.rose },
            },
          ],
          "bars",
          "zero",
          "NET TRADE · $ MN",
          latestWindow,
        )
      : emptyChart("NET TRADE · $ MN");

  const hero = usdMillionHero(net12m);
  return {
    type: "entity",
    typeLabel: "ENTITY TRADE",
    id: slice.isin,
    canonicalLabel: "ISIN",
    canonicalId: slice.isin,
    title: slice.display_name,
    subtitle: `${slice.legal_name} · ${slice.listing_status.charAt(0).toUpperCase()}${slice.listing_status.slice(1)}`,
    heroLabel: "NET TRADE · 12 MONTHS",
    heroNumber: hero.number,
    heroUnit: hero.unit,
    heroTone: toneFor(net12m),
    delta,
    warning:
      slice.listing_status === "listed"
        ? null
        : `${slice.listing_status.toUpperCase()} ENTITY · CHECK REGISTRY STATUS`,
    stats: [
      stat("EXPORTS 12M", formatUsdCompact(exports12m), "positive"),
      stat("IMPORTS 12M", formatUsdCompact(imports12m), "negative"),
      stat("HSN CODES", formatCount(slice.hsn_codes.length), "neutral"),
    ],
    chart,
    source: "MoCI TradeStat · ArthaGraph registry mapping",
    license: licenseText(slice.licenses),
    asOf: latest?.month ?? slice.trade_timeseries[0]?.month ?? "1970-01-01",
    permalink: `/entities/${slice.isin}/`,
  };
}

function taxonomyLabel(taxonomy: string): string {
  return taxonomy.replace(/^itc_hs_/, "HS ");
}

function hsnWarning(slice: HsnSlice, points: readonly HsnTradePoint[]): string | null {
  const first = points[0];
  const latest = lastOf(points);
  if (first === undefined || latest === undefined) return null;
  if (first.unit_code !== latest.unit_code) {
    return `UNIT ${first.unit_code} → ${latest.unit_code} · YOY BLOCKED`;
  }
  const transition = slice.taxonomy_transitions.find((entry) => entry.change_type !== "unchanged");
  if (transition !== undefined) {
    return `${taxonomyLabel(transition.from_taxonomy)} → ${taxonomyLabel(
      transition.to_taxonomy,
    )} ${transition.change_type.replaceAll("_", " ").toUpperCase()} · YOY BLOCKED`;
  }
  if (!latest.comparable_yoy) return "YOY NOT COMPARABLE · METHOD NOTE REQUIRED";
  return null;
}

function hsnDelta(
  latest: HsnTradePoint | undefined,
  previous: HsnTradePoint | undefined,
): DeltaPill | null {
  if (latest === undefined) return null;
  if (latest.comparable_yoy && latest.yoy_export_pct !== null) {
    const value = latest.yoy_export_pct;
    const arrow = value > 0 ? "▲" : value < 0 ? "▼" : "■";
    return {
      text: `${arrow} ${Math.abs(value).toFixed(1)}% YOY EXPORTS`,
      tone: value > 0 ? "positive" : value < 0 ? "negative" : "neutral",
    };
  }
  if (previous === undefined) return null;
  return percentDeltaPill(
    latest.export_value_usd_mn,
    previous.export_value_usd_mn,
    "MOM",
    "EXPORTS",
  );
}

export function buildHsnCard(slice: HsnSlice): CardModel {
  const points = [...slice.timeseries].sort(byMonth);
  const latest = lastOf(points);
  const previous = previousOf(points);
  if (latest === undefined) {
    throw new Error(`HsnSlice ${slice.hsn_code} has no timeseries points`);
  }
  const window = lastMonths(points, 12);
  const exportsPoints: ChartPoint[] = window.map((point) => ({
    month: point.month,
    value: point.export_value_usd_mn,
  }));
  const importsPoints: ChartPoint[] = window.map((point) => ({
    month: point.month,
    value: point.import_value_usd_mn,
  }));
  const chart =
    window.length >= 2
      ? chartBase(
          [
            { label: "EXPORTS", color: THEME.emerald, values: exportsPoints },
            { label: "IMPORTS", color: THEME.rose, values: importsPoints },
          ],
          "lines",
          "zero",
          "EXPORTS × IMPORTS · $ MN",
          window,
        )
      : emptyChart("EXPORTS × IMPORTS · $ MN");

  const net = latest.export_value_usd_mn - latest.import_value_usd_mn;
  const hero = usdMillionHero(net);
  const partner =
    topPartner(slice.partners_12m, "export") ?? topPartner(slice.partners_12m, "import");
  const partnerValue =
    partner === null
      ? "n/a"
      : `${partner.partner_iso2.toUpperCase()} · ${partner.share_pct.toFixed(1)}%`;

  return {
    type: "hsn",
    typeLabel: "HSN TRADE",
    id: slice.hsn_code,
    canonicalLabel: "HSN8",
    canonicalId: slice.hsn_code,
    title: `HS ${slice.hsn_code}`,
    subtitle: truncateText(slice.description, 150),
    heroLabel: `NET TRADE · ${formatMonthShort(latest.month)} ${latest.month.slice(0, 4)}`,
    heroNumber: hero.number,
    heroUnit: hero.unit,
    heroTone: toneFor(net),
    delta: hsnDelta(latest, previous),
    warning: hsnWarning(slice, points),
    stats: [
      stat("EXPORTS", formatUsdCompact(latest.export_value_usd_mn), "positive"),
      stat("IMPORTS", formatUsdCompact(latest.import_value_usd_mn), "negative"),
      stat("TOP PARTNER", partnerValue, "neutral"),
    ],
    chart,
    source: `MoCI TradeStat · unit ${slice.unit_code}`,
    license: licenseText(slice.licenses),
    asOf: slice.as_of_month,
    permalink: `/trade/hsn/${slice.hsn_code}/`,
  };
}

const MARKET_EQUITY_SECTOR_ID = "sec:total-market-equity";

function isMarketEquityCard(card: DivergenceCardData): boolean {
  return card.sector_id === MARKET_EQUITY_SECTOR_ID;
}

function divergenceSubtitle(card: DivergenceCardData): string {
  if (isMarketEquityCard(card)) {
    const fpiOutflow = card.fpi_net_inr_cr < 0;
    const domesticInflow = card.domestic_net_inr_cr > 0;
    const absorption = card.absorption_ratio;
    if (fpiOutflow && domesticInflow && absorption !== null && absorption >= 1) {
      return "Market-wide equity demand absorbed all FPI equity selling";
    }
    if (fpiOutflow && domesticInflow && absorption !== null) {
      return `Market-wide equity demand offset ${Math.round(absorption * 100)}% of FPI equity selling`;
    }
    if (fpiOutflow) return "FPI equity sold as market-wide equity demand fell";
    if (!domesticInflow) return "FPI equity buying while market-wide equity demand fell";
    return "FPI and market-wide equity inflows moved together";
  }
  const fpiOutflow = card.fpi_net_inr_cr < 0;
  const domesticPositive = card.domestic_net_inr_cr >= 0;
  if (fpiOutflow) {
    return domesticPositive
      ? "Sector FPI sold against market-wide equity demand"
      : "Sector FPI sold as market-wide equity demand fell";
  }
  return domesticPositive
    ? "Sector FPI buying alongside market-wide equity demand"
    : "Sector FPI bought while market-wide equity demand fell";
}

function divergenceChart(
  monthly: readonly DivergencePoint[],
  direction: DivergenceCardData["fpi_direction"],
): ChartModel {
  const points = [...monthly].sort(byMonth);
  const fpi: ChartPoint[] = points.map((point) => ({
    month: point.month,
    value: point.fpi_net_inr_cr,
  }));
  const domestic: ChartPoint[] = points.map((point) => ({
    month: point.month,
    value: point.domestic_net_inr_cr,
  }));
  return chartBase(
    [
      {
        label: "FPI EQ NET",
        color: direction === "inflow" ? THEME.emerald : THEME.rose,
        values: fpi,
        signedColors: { positive: THEME.emerald, negative: THEME.rose },
      },
      { label: "AMFI MKT-WIDE EQ", color: THEME.sky, values: domestic },
    ],
    "bars",
    "zero",
    "MONTHLY FLOWS · ₹ CR",
    points,
  );
}

export function buildDivergenceCard(card: DivergenceCardData): CardModel {
  const monthly = [...card.monthly].sort(byMonth);
  const first = monthly[0];
  const latest = lastOf(monthly);
  const delta =
    first !== undefined && latest !== undefined
      ? percentDeltaPill(latest.fpi_net_inr_cr, first.fpi_net_inr_cr, `${card.window_months}M`, "")
      : null;
  const hero = inrCroreHero(card.fpi_net_inr_cr);
  const market = isMarketEquityCard(card);

  return {
    type: "divergence",
    typeLabel: market ? "TOTAL MARKET EQUITY DIVERGENCE" : "SECTOR FLOW DIVERGENCE",
    id: card.slug,
    canonicalLabel: "ID",
    canonicalId: card.sector_id,
    title: card.sector_name,
    subtitle: divergenceSubtitle(card),
    heroLabel: `FPI EQUITY NET · ${card.window_months}M WINDOW`,
    heroNumber: hero.number,
    heroUnit: hero.unit,
    heroTone: toneFor(card.fpi_net_inr_cr),
    delta,
    warning: market ? null : "MARKET-WIDE DOMESTIC CONTEXT · NOT SECTOR FLOW",
    stats: [
      stat(
        market ? "AMFI DOMESTIC EQ" : "AMFI MKT-WIDE EQ",
        formatInrCompact(card.domestic_net_inr_cr, true),
        toneFor(card.domestic_net_inr_cr),
      ),
      market
        ? stat("ABSORPTION", formatRatio(card.absorption_ratio), "neutral")
        : stat("DOMESTIC SCOPE", "MKT-WIDE", "neutral"),
      stat(
        "LATEST MONTH",
        formatInrCompact(latest?.fpi_net_inr_cr ?? card.fpi_net_inr_cr),
        toneFor(latest?.fpi_net_inr_cr ?? card.fpi_net_inr_cr),
      ),
    ],
    chart: divergenceChart(monthly, card.fpi_direction),
    source: "NSDL FPI equity · AMFI market-wide equity",
    license: card.license,
    asOf: card.as_of_month,
    permalink: market ? "/#divergences" : `/sectors/${card.slug}/#divergence`,
  };
}

export function buildDefaultCard(bundle: InputBundle): CardModel {
  const release = bundle.manifest?.data;
  const months = release?.coverage.month_count ?? bundle.sectors[0]?.data.timeseries.length ?? 0;
  const snapshot = release?.snapshot_date ?? bundle.snapshotDate;
  return {
    type: "default",
    typeLabel: "OVERVIEW / 01",
    id: "default",
    canonicalLabel: "SNAPSHOT",
    canonicalId: snapshot,
    title: "ArthaGraph",
    subtitle: "India's capital flows and real trade, compiled into one static ledger.",
    heroLabel: "COVERAGE",
    heroNumber: String(months),
    heroUnit: "MONTHS",
    heroTone: "accent",
    delta: null,
    warning: null,
    stats: [
      stat("SECTORS", formatCount(bundle.sectors.length)),
      stat("HSN8 CODES", formatCount(bundle.hsn.length)),
      stat("ENTITY PAGES", formatCount(bundle.entities.length)),
    ],
    chart: emptyChart(
      "NSDL FPI · AMFI · MoCI TRADESTAT",
      "Static release · no request-time database",
    ),
    source: "NSDL FPI · AMFI monthly · MoCI TradeStat",
    license: licenseText(
      release?.licenses ?? ["GODL-India", "Upstream-Attributed-NonCommercial-Research"],
    ),
    asOf: snapshot,
    permalink: "/",
  };
}

function planned(
  type: PlannedCard["type"],
  id: string,
  sourceFile: string,
  model: CardModel,
): PlannedCard {
  return { type, id, sourceFile, model };
}

/**
 * Turn validated slices into deterministic render plans. The order is fixed by
 * card type and id so manifests and caches are byte-stable.
 */
export function planCards(bundle: InputBundle): readonly PlannedCard[] {
  const cards: PlannedCard[] = [
    planned("default", "default", "releases/latest.json", buildDefaultCard(bundle)),
  ];
  for (const source of bundle.sectors) {
    cards.push(
      planned("sector", source.data.slug, source.relativePath, buildSectorCard(source.data)),
    );
  }
  for (const source of bundle.entities) {
    cards.push(
      planned("entity", source.data.isin, source.relativePath, buildEntityCard(source.data)),
    );
  }
  for (const source of bundle.hsn) {
    cards.push(
      planned("hsn", source.data.hsn_code, source.relativePath, buildHsnCard(source.data)),
    );
  }
  for (const source of bundle.divergences) {
    cards.push(
      planned(
        "divergence",
        source.data.slug,
        source.relativePath,
        buildDivergenceCard(source.data),
      ),
    );
  }

  const order: Record<PlannedCard["type"], number> = {
    default: -1,
    sector: 0,
    divergence: 1,
    entity: 2,
    hsn: 3,
  };
  return cards.sort((left, right) => {
    const typeOrder = order[left.type] - order[right.type];
    return typeOrder !== 0 ? typeOrder : compareStrings(left.id, right.id);
  });
}
