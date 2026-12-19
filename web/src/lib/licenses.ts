import type { LicenseId } from "@arthagraph/contracts";

export interface LicenseDefinition {
  id: LicenseId;
  short: string;
  label: string;
  url: string;
  note: string;
}

export const LICENSE_DEFINITIONS: Record<LicenseId, LicenseDefinition> = {
  "DGCA-Website-Attributed-Reuse": {
    id: "DGCA-Website-Attributed-Reuse",
    short: "DGCA attributed reuse",
    label: "DGCA website copyright policy",
    url: "https://www.dgca.gov.in/digigov-portal/jsp/dgca/footerLink/WebsitePolicy.jsp",
    note: "For DGCA-owned material only: acknowledge the source, reproduce accurately, and do not use it in a derogatory or misleading context. Third-party copyright is excluded. This is not GODL-India.",
  },
  "GODL-India": {
    id: "GODL-India",
    short: "GODL-India",
    label: "Government Open Data License — India",
    url: "https://data.gov.in/government-open-data-license-india",
    note: "TradeStat rows are published under the Government Open Data License — India. Attribution: DGCI&S / Ministry of Commerce & Industry, Government of India.",
  },
  "Upstream-Attributed-NonCommercial-Research": {
    id: "Upstream-Attributed-NonCommercial-Research",
    short: "Upstream-Attributed",
    label: "Upstream attributed — non-commercial research",
    url: "https://www.nsdl.co.in/",
    note: "NSDL FPI and AMFI monthly aggregates remain attributed to their publishers. No endorsement is implied. Check each upstream's terms before commercial reuse.",
  },
};

export interface SourceDefinition {
  key: "nsdl" | "amfi" | "tradestat" | "dgca" | "registry";
  label: string;
  short: string;
  url: string;
  license: LicenseId | null;
  note: string;
}

export const SOURCES: Record<SourceDefinition["key"], SourceDefinition> = {
  nsdl: {
    key: "nsdl",
    label: "NSDL FPI Monitor",
    short: "NSDL FPI",
    url: "https://www.fpi.nsdl.co.in/",
    license: "Upstream-Attributed-NonCommercial-Research",
    note: "Fortnightly and month-end foreign portfolio investor sector flows and assets under custody.",
  },
  amfi: {
    key: "amfi",
    label: "AMFI monthly flows",
    short: "AMFI",
    url: "https://www.amfiindia.com/",
    license: "Upstream-Attributed-NonCommercial-Research",
    note: "Monthly market-wide equity mutual-fund flows published by the Association of Mutual Funds in India; not sector-level domestic flows.",
  },
  tradestat: {
    key: "tradestat",
    label: "DGFT TradeStat (MoCI)",
    short: "TradeStat",
    url: "https://tradestat.commerce.gov.in/",
    license: "GODL-India",
    note: "Monthly partner-level export and import records keyed on HS taxonomy, HSN8, partner ISO2, period, and flow direction.",
  },
  dgca: {
    key: "dgca",
    label: "Directorate General of Civil Aviation, India",
    short: "DGCA",
    url: "https://www.dgca.gov.in/",
    license: "DGCA-Website-Attributed-Reuse",
    note: "Reviewed DGCA-owned observations only; this identifier does not authorize publication.",
  },
  registry: {
    key: "registry",
    label: "ArthaGraph registry",
    short: "Registry",
    url: "https://github.com/cryptus-neoxys/arthagraph",
    license: null,
    note: "Human-reviewed sector, entity, ISIN, CIN, and HSN8 mappings. Draft mappings never ship.",
  },
};

export function sourceForProvenanceId(id: string): SourceDefinition | null {
  if (id.startsWith("prov:nsdl_fpi")) return SOURCES.nsdl;
  if (/^prov:dgca(?:$|[._:-])/.test(id)) return SOURCES.dgca;
  if (id.startsWith("prov:amfi")) return SOURCES.amfi;
  if (id.startsWith("prov:tradestat")) return SOURCES.tradestat;
  if (id.startsWith("prov:registry") || id.startsWith("prov:entity")) return SOURCES.registry;
  return null;
}

export function sourcesForProvenance(ids: readonly string[]): SourceDefinition[] {
  const seen = new Set<SourceDefinition["key"]>();
  const out: SourceDefinition[] = [];
  for (const id of ids) {
    const source = sourceForProvenanceId(id);
    if (source && !seen.has(source.key)) {
      seen.add(source.key);
      out.push(source);
    }
  }
  return out;
}

export function licensesForSources(sources: readonly SourceDefinition[]): LicenseId[] {
  const seen = new Set<LicenseId>();
  const out: LicenseId[] = [];
  for (const source of sources) {
    if (source.license && !seen.has(source.license)) {
      seen.add(source.license);
      out.push(source.license);
    }
  }
  return out;
}

export const UPSTREAM_SOURCES = [SOURCES.nsdl, SOURCES.amfi, SOURCES.tradestat] as const;

export const GITHUB_REPO = "https://github.com/cryptus-neoxys/arthagraph";

export const SITE_NAME = "ArthaGraph";
export const SITE_TAGLINE = "India capital flows and real trade telemetry";
