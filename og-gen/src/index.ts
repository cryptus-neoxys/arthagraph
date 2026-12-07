import type { DivergenceCardData } from "@arthagraph/contracts";

export interface OgCardPlan {
  readonly width: 1200;
  readonly height: 630;
  readonly sectorId: string;
  readonly sectorName: string;
  readonly asOfMonth: string;
  readonly headline: string;
  readonly subhead: string;
  readonly fpiNetInrCr: number;
  readonly domesticNetInrCr: number;
  readonly absorptionRatio: number | null;
  readonly direction: "inflow" | "outflow";
  readonly footer: string;
}

/**
 * Turn a divergence card slice into the immutable layout inputs for a
 * 1200x630 social card. Rendering (satori/resvg) lands in Wave 1; this function
 * stays pure and type-only so it can be tested without a font or WASM runtime.
 */
export function planDivergenceCard(card: DivergenceCardData): OgCardPlan {
  return {
    width: 1200,
    height: 630,
    sectorId: card.sector_id,
    sectorName: card.sector_name,
    asOfMonth: card.as_of_month,
    headline: card.headline,
    subhead: card.subhead,
    fpiNetInrCr: card.fpi_net_inr_cr,
    domesticNetInrCr: card.domestic_net_inr_cr,
    absorptionRatio: card.absorption_ratio,
    direction: card.fpi_direction,
    footer: card.source_note,
  };
}
