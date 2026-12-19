import type { DivergenceCardData, LicenseId } from "@arthagraph/contracts";
import type { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";

import { type DataClient, isRecord } from "../data-client.js";
import { dataUnavailable } from "../errors.js";
import { failure, responseEnvelopeSchema, success } from "../response.js";
import { normalizeLicenses } from "./shared.js";

export const divergenceInput = z
  .object({
    limit: z
      .number()
      .int()
      .min(1)
      .max(50)
      .default(10)
      .describe("Maximum divergence cards to return, between 1 and 50 (default 10)."),
  })
  .strict();

const MARKET_EQUITY_SECTOR_ID = "sec:total-market-equity";

/**
 * Older releases and golden fixtures may still carry sector-level AMFI values
 * and an absorption ratio. The public surface must never claim that market-wide
 * AMFI demand belongs to one sector, so normalize those fields on read.
 */
export function normalizeDivergenceCard(card: DivergenceCardData): DivergenceCardData {
  if (card.sector_id === MARKET_EQUITY_SECTOR_ID) return card;
  const fpiOutflow = card.fpi_net_inr_cr < 0;
  const domesticPositive = card.domestic_net_inr_cr >= 0;
  return {
    ...card,
    absorption_ratio: null,
    headline: fpiOutflow
      ? domesticPositive
        ? "Sector FPI sold against market-wide equity demand"
        : "Sector FPI sold as market-wide equity demand fell"
      : domesticPositive
        ? "Sector FPI buying alongside market-wide equity demand"
        : "Sector FPI bought while market-wide equity demand fell",
    subhead:
      `${card.window_months}-month ${card.sector_name.toLowerCase()} FPI net vs market-wide AMFI equity MF inflow in INR crore. Domestic is market-wide, not sector-specific.`.slice(
        0,
        200,
      ),
  };
}

export function registerDivergenceTool(server: McpServer, client: DataClient): void {
  server.registerTool(
    "get_latest_divergences",
    {
      title: "Get latest FPI-versus-market-wide-equity divergences",
      description: `Return the latest ArthaGraph divergence cards: the total-market equity comparison and sectors where foreign portfolio equity flows and market-wide domestic equity demand diverge.

Each card includes the as-of month, its \`window_months\` length, FPI equity net, AMFI market-wide equity net, an absorption ratio that is exact only on the total-market card, direction, headline, subhead, and monthly series. Sector cards use the same market-wide AMFI denominator as context and never claim sector-level domestic flows. The total-market card leads, then cards are sorted by newest month and largest FPI outflow.

Snapshot: reads divergence/<slug>.json files listed in the latest release manifest from ARTHAGRAPH_DATA_URL.
License: NSDL and AMFI-derived fields are Upstream-Attributed-NonCommercial-Research.`,
      inputSchema: divergenceInput,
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
        const manifest = await client.getManifest();
        const files = manifest.files.filter(
          (file) =>
            file.schema_name === "DivergenceCardData" && !file.path.startsWith("divergences/"),
        );
        if (files.length === 0) {
          throw dataUnavailable("The current release does not publish divergence cards.", {
            release_id: manifest.release_id,
          });
        }

        const loaded = await Promise.all(
          files.map(async (file) => ({
            card: normalizeDivergenceCard(
              await client.getJson(file.path, (value) => asDivergenceCard(value, file.path)),
            ),
            path: file.path,
          })),
        );

        loaded.sort((left, right) => {
          const leftMarket = left.card.sector_id === "sec:total-market-equity";
          const rightMarket = right.card.sector_id === "sec:total-market-equity";
          if (leftMarket !== rightMarket) return leftMarket ? -1 : 1;
          const month = right.card.as_of_month.localeCompare(left.card.as_of_month);
          if (month !== 0) {
            return month;
          }
          const flow = left.card.fpi_net_inr_cr - right.card.fpi_net_inr_cr;
          if (flow !== 0) {
            return flow;
          }
          return left.card.sector_name.localeCompare(right.card.sector_name, "en");
        });

        const page = loaded.slice(0, input.limit);
        const licenses: LicenseId[] = normalizeLicenses(
          loaded.map(({ card }) => card.license),
          manifest.licenses,
        );

        return success(
          {
            as_of_month: loaded[0]?.card.as_of_month ?? null,
            total: loaded.length,
            count: page.length,
            has_more: page.length < loaded.length,
            items: page.map(({ card, path }) => ({
              ...card,
              source_url: client.sourceUrl(path),
            })),
          },
          client,
          manifest,
          "releases/latest.json",
          licenses,
        );
      } catch (error) {
        return failure(error);
      }
    },
  );
}

function asDivergenceCard(value: unknown, path: string): DivergenceCardData {
  if (
    !isRecord(value) ||
    typeof value.sector_id !== "string" ||
    typeof value.sector_name !== "string" ||
    typeof value.slug !== "string" ||
    typeof value.as_of_month !== "string" ||
    typeof value.fpi_net_inr_cr !== "number" ||
    typeof value.domestic_net_inr_cr !== "number" ||
    typeof value.headline !== "string" ||
    typeof value.subhead !== "string" ||
    !Array.isArray(value.monthly) ||
    (value.license !== "DGCA-Website-Attributed-Reuse" &&
      value.license !== "GODL-India" &&
      value.license !== "Upstream-Attributed-NonCommercial-Research")
  ) {
    throw dataUnavailable("The published divergence card is malformed.", { path });
  }
  return value as unknown as DivergenceCardData;
}
