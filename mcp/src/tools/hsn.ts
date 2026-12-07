import type { FlowDirection, HsnPartnerRow, HsnSlice, UnitCode } from "@arthagraph/contracts";
import type { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";

import { type DataClient, isRecord } from "../data-client.js";
import { ArthagraphError, dataUnavailable, invalidInput, notFound } from "../errors.js";
import { failure, responseEnvelopeSchema, success } from "../response.js";
import { normalizeLicenses, round, takeRecentMonths } from "./shared.js";

const WORLD_PARTNER = "WL";
const PARTNER_PATTERN = /^[A-Z]{2}$/;

export const hsnInput = z
  .object({
    hsn_code: z
      .string()
      .trim()
      .min(1)
      .max(16)
      .describe(
        "ITC-HS code, one to eight digits. Short codes are left-padded to eight digits (541 becomes 00000541).",
      ),
    partner_iso2: z
      .string()
      .trim()
      .length(2)
      .optional()
      .describe(
        "Two-letter ISO 3166-1 alpha-2 partner code, or WL for the world aggregate. Omit for WL.",
      ),
    months: z
      .number()
      .int()
      .min(1)
      .max(60)
      .default(24)
      .describe("Trailing months of HSN trade telemetry to return, between 1 and 60 (default 24)."),
  })
  .strict();

interface FlowAggregate {
  flow_direction: FlowDirection;
  value_usd_mn: number;
  share_pct: number;
  quantity: number | null;
  unit_code: UnitCode;
  unit_price_usd: number | null;
  partner_count: number;
}

export function registerHsnTool(server: McpServer, client: DataClient): void {
  server.registerTool(
    "get_trade_hsn",
    {
      title: "Get HSN real-trade telemetry",
      description: `Return monthly export/import values, quantities, unit prices, partner shares, and listed-company exposure for one eight-digit ITC-HS code.

partner_iso2 defaults to WL, the world aggregate computed from the published partner rows. Pass a two-letter partner code (for example CN) for a single-country view. YoY fields are null when the taxonomy or unit code changed; never compare unit prices across different unit_code values.

Snapshot: reads hsn/<hsn_code>.json from the release pinned by ARTHAGRAPH_DATA_URL. Values are USD million.
License: TradeStat-derived fields are GODL-India.`,
      inputSchema: hsnInput,
      outputSchema: responseEnvelopeSchema,
      annotations: {
        readOnlyHint: true,
        destructiveHint: false,
        idempotentHint: true,
        openWorldHint: true,
      },
    },
    async (input) => {
      try {
        const hsnCode = normalizeHsnCode(input.hsn_code);
        const partner = (input.partner_iso2 ?? WORLD_PARTNER).toUpperCase();
        if (!PARTNER_PATTERN.test(partner)) {
          throw invalidInput("partner_iso2 must be a two-letter country code or WL.", {
            partner_iso2: input.partner_iso2,
          });
        }

        const path = `hsn/${hsnCode}.json`;
        let raw: unknown;
        try {
          raw = await client.getJson<unknown>(path);
        } catch (error) {
          if (error instanceof ArthagraphError && error.code === "NOT_FOUND") {
            return failure(
              notFound(`No HSN slice is published for ${hsnCode}.`, {
                hsn_code: hsnCode,
                hint: "Use search_indian_economy with kind='hsn' to find a published code.",
              }),
            );
          }
          throw error;
        }

        const slice = asHsnSlice(raw, hsnCode);
        const availablePartners = [
          ...new Set(slice.partners_12m.map((row) => row.partner_iso2.toUpperCase())),
        ].sort();

        let partners: HsnPartnerRow[];
        if (partner === WORLD_PARTNER) {
          partners = topPartners(slice.partners_12m, 5);
        } else {
          partners = slice.partners_12m.filter((row) => row.partner_iso2.toUpperCase() === partner);
          if (partners.length === 0) {
            throw notFound(`No partner rows are published for ${partner} under ${hsnCode}.`, {
              hsn_code: hsnCode,
              partner_iso2: partner,
              available_partners: availablePartners,
            });
          }
        }

        const flows = {
          export: aggregateFlow(
            partner === WORLD_PARTNER
              ? slice.partners_12m.filter((row) => row.flow_direction === "export")
              : partners.filter((row) => row.flow_direction === "export"),
          ),
          import: aggregateFlow(
            partner === WORLD_PARTNER
              ? slice.partners_12m.filter((row) => row.flow_direction === "import")
              : partners.filter((row) => row.flow_direction === "import"),
          ),
        };

        const timeseries = takeRecentMonths(slice.timeseries, input.months);
        const manifest = await client.getManifest();

        return success(
          {
            ...slice,
            partner_iso2: partner,
            world_aggregate: partner === WORLD_PARTNER,
            flows,
            partners,
            partners_12m: partners,
            available_partners: availablePartners,
            latest: timeseries.at(-1) ?? null,
            timeseries,
            months_requested: input.months,
            months_returned: new Set(timeseries.map((point) => point.month)).size,
          },
          client,
          manifest,
          path,
          normalizeLicenses(slice.licenses, manifest.licenses),
        );
      } catch (error) {
        return failure(error);
      }
    },
  );
}

function normalizeHsnCode(raw: string): string {
  const cleaned = raw.replace(/[\s.-]/g, "");
  if (!/^\d{1,8}$/.test(cleaned)) {
    throw invalidInput("hsn_code must contain one to eight digits.", { hsn_code: raw });
  }
  return cleaned.padStart(8, "0");
}

function aggregateFlow(rows: readonly HsnPartnerRow[]): FlowAggregate | null {
  if (rows.length === 0) {
    return null;
  }
  const first = rows[0];
  if (!first) {
    return null;
  }
  const unitCode = first.unit_code;
  const sameUnit = rows.every((row) => row.unit_code === unitCode);
  const value = rows.reduce((total, row) => total + row.value_usd_mn, 0);
  const hasAllQuantities = sameUnit && rows.every((row) => typeof row.quantity === "number");
  const quantity = hasAllQuantities
    ? rows.reduce((total, row) => total + (row.quantity ?? 0), 0)
    : null;
  const unitPrice =
    quantity !== null && quantity > 0 ? round((value * 1_000_000) / quantity) : null;

  return {
    flow_direction: first.flow_direction,
    value_usd_mn: round(value),
    // The published partner shares are rounded independently; a world view is 100%.
    share_pct: rows.length > 1 ? 100 : round(first.share_pct),
    quantity: quantity === null ? null : round(quantity),
    unit_code: unitCode,
    unit_price_usd: unitPrice,
    partner_count: new Set(rows.map((row) => row.partner_iso2)).size,
  };
}

function topPartners(rows: readonly HsnPartnerRow[], perFlow: number): HsnPartnerRow[] {
  const selected: HsnPartnerRow[] = [];
  for (const flow of ["export", "import"] as const) {
    const ranked = rows
      .filter((row) => row.flow_direction === flow)
      .sort((left, right) => right.value_usd_mn - left.value_usd_mn)
      .slice(0, perFlow);
    selected.push(...ranked);
  }
  return selected;
}

function asHsnSlice(value: unknown, hsnCode: string): HsnSlice {
  if (
    !isRecord(value) ||
    typeof value.hsn_code !== "string" ||
    typeof value.description !== "string" ||
    typeof value.hs_taxonomy !== "string" ||
    typeof value.unit_code !== "string" ||
    !Array.isArray(value.timeseries) ||
    !Array.isArray(value.partners_12m) ||
    !Array.isArray(value.top_entities)
  ) {
    throw dataUnavailable("The published HSN slice is malformed.", {
      path: `hsn/${hsnCode}.json`,
    });
  }
  return value as unknown as HsnSlice;
}
