import type { DivergenceCardData } from "@arthagraph/contracts";

/**
 * AMFI publishes one market-wide equity mutual-fund inflow series. It does not
 * publish sector-level domestic flows, so only the synthetic total-market card
 * may present an absorption ratio. Sector cards show the same market-wide
 * denominator as context and never claim it as their own inflow.
 */
export const MARKET_EQUITY_SECTOR_ID = "sec:total-market-equity";
export const MARKET_WIDE_EQUITY_LABEL = "AMFI Mkt-Wide Equity";

type DivergenceCardLike = Pick<
  DivergenceCardData,
  | "sector_id"
  | "sector_name"
  | "slug"
  | "window_months"
  | "fpi_net_inr_cr"
  | "domestic_net_inr_cr"
  | "absorption_ratio"
>;

export function isMarketEquityCard(card: Pick<DivergenceCardLike, "sector_id">): boolean {
  return card.sector_id === MARKET_EQUITY_SECTOR_ID;
}

export function divergenceWindowLabel(months: number): string {
  return `${months}-month`;
}

export function divergenceWindowChip(months: number): string {
  return `${months}M`;
}

export function divergenceHref(card: DivergenceCardLike): string {
  return isMarketEquityCard(card) ? "/#divergences" : `/sector/${card.slug}/#divergence`;
}

export function divergenceCanonicalPath(card: DivergenceCardLike): string {
  return isMarketEquityCard(card) ? "/" : `/sector/${card.slug}/`;
}

export function divergenceCta(card: DivergenceCardLike): string {
  return isMarketEquityCard(card) ? "Open overview" : "Open sector";
}

export function divergenceFpiLabel(card: DivergenceCardLike): string {
  return isMarketEquityCard(card) ? "Total NSDL FPI equity net" : "Sector NSDL FPI equity net";
}

export function divergenceDomesticLabel(card: DivergenceCardLike): string {
  return isMarketEquityCard(card) ? "AMFI domestic equity net" : MARKET_WIDE_EQUITY_LABEL;
}

/**
 * Absorption is mathematically exact only on the total-market card. On sector
 * cards the domestic number is market-wide, so returning null here prevents a
 * sector from claiming the whole market's inflow.
 */
export function divergenceAbsorption(card: DivergenceCardLike): number | null {
  return isMarketEquityCard(card) ? card.absorption_ratio : null;
}

export function divergenceHeadline(card: DivergenceCardLike): string {
  const fpiOutflow = card.fpi_net_inr_cr < 0;
  const domesticPositive = card.domestic_net_inr_cr >= 0;

  if (isMarketEquityCard(card)) {
    const absorption = card.absorption_ratio;
    const domesticInflow = card.domestic_net_inr_cr > 0;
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

  if (fpiOutflow) {
    return domesticPositive
      ? "Sector FPI sold against market-wide equity demand"
      : "Sector FPI sold as market-wide equity demand fell";
  }
  return domesticPositive
    ? "Sector FPI buying alongside market-wide equity demand"
    : "Sector FPI bought while market-wide equity demand fell";
}

export function divergenceSubhead(card: DivergenceCardLike): string {
  const window = divergenceWindowLabel(card.window_months);
  if (isMarketEquityCard(card)) {
    return `${window} total NSDL FPI equity net vs AMFI market-wide equity MF net inflow in INR crore.`;
  }
  return `${window} ${card.sector_name.toLowerCase()} FPI net vs market-wide AMFI equity MF inflow in INR crore. Domestic is market-wide, not sector-specific.`;
}

export function divergenceBasisNote(card: DivergenceCardLike): string {
  if (isMarketEquityCard(card)) {
    return card.absorption_ratio === null
      ? "Total NSDL FPI equity and market-wide AMFI equity are compared on the same total-market basis."
      : "Absorption compares total NSDL FPI equity with market-wide AMFI equity demand, so the ratio is exact.";
  }
  return "AMFI equity demand is market-wide, not this sector's inflow. No sector absorption ratio is claimed.";
}

export function divergenceChartLabel(card: DivergenceCardLike): string {
  return `${card.sector_name} ${divergenceWindowLabel(card.window_months)} FPI and market-wide equity net flows`;
}

const LEGACY_AMFI_SECTOR_NOTE = /domestic flows use AMFI\s+monthly/i;

/** Replace the pre-fix sector note so old releases cannot imply sector-level AMFI. */
export function displaySectorNote(note: string): string {
  return LEGACY_AMFI_SECTOR_NOTE.test(note)
    ? "AMFI domestic equity is market-wide, not sector-specific."
    : note;
}

export function sortDivergences(cards: readonly DivergenceCardData[]): DivergenceCardData[] {
  return [...cards].sort((left, right) => {
    const leftMarket = isMarketEquityCard(left);
    const rightMarket = isMarketEquityCard(right);
    if (leftMarket !== rightMarket) return leftMarket ? -1 : 1;
    const flow = Math.abs(right.fpi_net_inr_cr) - Math.abs(left.fpi_net_inr_cr);
    if (flow !== 0) return flow;
    return left.slug.localeCompare(right.slug, "en");
  });
}
