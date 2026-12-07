import { formatUsdPerUnit, unitLabel } from "./format";
import type { HsnPartnerRecord } from "./types";

const COUNTRY_NAMES: Record<string, string> = {
  AE: "United Arab Emirates",
  AF: "Afghanistan",
  AR: "Argentina",
  AT: "Austria",
  AU: "Australia",
  BD: "Bangladesh",
  BE: "Belgium",
  BH: "Bahrain",
  BR: "Brazil",
  BT: "Bhutan",
  CA: "Canada",
  CH: "Switzerland",
  CL: "Chile",
  CN: "China",
  CO: "Colombia",
  CZ: "Czechia",
  DE: "Germany",
  DK: "Denmark",
  EG: "Egypt",
  ES: "Spain",
  FI: "Finland",
  FR: "France",
  GB: "United Kingdom",
  GR: "Greece",
  HK: "Hong Kong SAR",
  HU: "Hungary",
  ID: "Indonesia",
  IE: "Ireland",
  IL: "Israel",
  IN: "India",
  IQ: "Iraq",
  IR: "Iran",
  IT: "Italy",
  JP: "Japan",
  KE: "Kenya",
  KH: "Cambodia",
  KR: "Korea, Republic of",
  KW: "Kuwait",
  LA: "Lao PDR",
  LK: "Sri Lanka",
  MM: "Myanmar",
  MX: "Mexico",
  MY: "Malaysia",
  NG: "Nigeria",
  NL: "Netherlands",
  NO: "Norway",
  NP: "Nepal",
  NZ: "New Zealand",
  OM: "Oman",
  PE: "Peru",
  PH: "Philippines",
  PK: "Pakistan",
  PL: "Poland",
  PT: "Portugal",
  QA: "Qatar",
  RO: "Romania",
  RU: "Russian Federation",
  SA: "Saudi Arabia",
  SE: "Sweden",
  SG: "Singapore",
  TH: "Thailand",
  TR: "Türkiye",
  TW: "Taiwan",
  UA: "Ukraine",
  US: "United States",
  VN: "Viet Nam",
  ZA: "South Africa",
};

const WORLD_CODES = new Set(["WL", "ALL", "WLD", "WORLD", "W"]);

const regionDisplayNames = (() => {
  try {
    return new Intl.DisplayNames(["en"], { type: "region" });
  } catch {
    return null;
  }
})();

/**
 * ISO 3166-1 alpha-2 codes from MoCI TradeStat are not all in the explicit
 * override table. Intl.DisplayNames fills the gaps without shipping a second
 * hand-maintained country list.
 */
function regionName(code: string): string | null {
  if (!/^[A-Z]{2}$/.test(code)) return null;
  try {
    const name = regionDisplayNames?.of(code);
    if (!name || name === code || name === "Unknown Region") return null;
    return name;
  } catch {
    return null;
  }
}

export function isWorldPartner(code: string | null | undefined): boolean {
  return WORLD_CODES.has((code ?? "").trim().toUpperCase());
}

export function partnerCode(code: string | null | undefined): string {
  const upper = (code ?? "").trim().toUpperCase();
  return upper || "ZZ";
}

/** Deterministic label: WL and ALL are world totals, never a country. */
export function partnerName(code: string | null | undefined): string {
  const upper = partnerCode(code);
  if (isWorldPartner(upper)) return "World Total";
  return COUNTRY_NAMES[upper] ?? regionName(upper) ?? upper;
}

export function partnerLabel(code: string | null | undefined): string {
  const upper = partnerCode(code);
  return isWorldPartner(upper) ? "World Total" : `${partnerName(upper)} (${upper})`;
}

export function sortPartners(rows: readonly HsnPartnerRecord[]): HsnPartnerRecord[] {
  return [...rows].sort((a, b) => {
    const aWorld = isWorldPartner(a.partner_iso2) ? 1 : 0;
    const bWorld = isWorldPartner(b.partner_iso2) ? 1 : 0;
    if (aWorld !== bWorld) return aWorld - bWorld;
    return b.value_usd_mn - a.value_usd_mn;
  });
}

export function rowsForDirection(
  rows: readonly HsnPartnerRecord[],
  direction: "export" | "import",
): HsnPartnerRecord[] {
  return sortPartners(rows.filter((row) => row.flow_direction === direction));
}

export interface ChinaImportSummary {
  row: HsnPartnerRecord | null;
  sharePct: number | null;
  landedPriceLabel: string;
  restPriceLabel: string | null;
  priceDeltaPct: number | null;
  unitCode: string | null;
}

/**
 * Compare China's landed import price with the quantity-weighted price of the
 * remaining partners. Rows with a different unit code are excluded: the
 * contract forbids comparing unit prices across unit changes.
 */
export function chinaImportSummary(
  rows: readonly HsnPartnerRecord[],
  fallbackUnit: string,
): ChinaImportSummary {
  const imports = rows.filter((row) => row.flow_direction === "import");
  const china = imports.find((row) => partnerCode(row.partner_iso2) === "CN") ?? null;

  if (!china) {
    return {
      row: null,
      sharePct: null,
      landedPriceLabel: "—",
      restPriceLabel: null,
      priceDeltaPct: null,
      unitCode: null,
    };
  }

  const unitCode = china.unit_code ?? fallbackUnit;
  const chinaPrice =
    china.unit_price_usd ??
    (china.quantity && china.quantity > 0
      ? (china.value_usd_mn * 1_000_000) / china.quantity
      : null);

  const comparable = imports.filter(
    (row) =>
      partnerCode(row.partner_iso2) !== "CN" &&
      !isWorldPartner(row.partner_iso2) &&
      row.unit_code === unitCode &&
      row.quantity !== null &&
      row.quantity > 0,
  );

  const restValue = comparable.reduce((sum, row) => sum + row.value_usd_mn, 0);
  const restQuantity = comparable.reduce((sum, row) => sum + (row.quantity ?? 0), 0);
  const restPrice = restQuantity > 0 ? (restValue * 1_000_000) / restQuantity : null;
  const delta =
    chinaPrice !== null && restPrice !== null && restPrice !== 0
      ? ((chinaPrice - restPrice) / restPrice) * 100
      : null;

  return {
    row: china,
    sharePct: china.share_pct,
    landedPriceLabel: formatUsdPerUnit(chinaPrice, unitCode),
    restPriceLabel: restPrice !== null ? formatUsdPerUnit(restPrice, unitCode) : null,
    priceDeltaPct: delta,
    unitCode,
  };
}

export function describeUnit(unitCode: string | null | undefined): string {
  return `USD per ${unitLabel(unitCode)}`;
}

export function partnerSourceLabel(partner: HsnPartnerRecord): string {
  return isWorldPartner(partner.partner_iso2)
    ? "World Total"
    : `${partnerName(partner.partner_iso2)} · ${partnerCode(partner.partner_iso2)}`;
}
