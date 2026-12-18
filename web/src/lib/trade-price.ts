import type { PartnerSummary } from "./types";

type PriceInput = Pick<PartnerSummary, "unitCode" | "quantity" | "valueUsdMn">;

export function weightedImportUnitPrice(
  partners: readonly PriceInput[],
  unitCode: string | null,
): number | null {
  if (unitCode === null) return null;

  let value = 0;
  let quantity = 0;
  for (const partner of partners) {
    if (partner.valueUsdMn === 0 && !partner.quantity) continue;
    if (partner.unitCode !== unitCode || partner.quantity === null || partner.quantity <= 0) {
      return null;
    }
    value += partner.valueUsdMn;
    quantity += partner.quantity;
  }
  return quantity > 0 && value > 0 ? (value * 1_000_000) / quantity : null;
}
