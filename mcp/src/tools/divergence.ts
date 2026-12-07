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

export function registerDivergenceTool(server: McpServer, client: DataClient): void {
  server.registerTool(
    "get_latest_divergences",
    {
      title: "Get latest FPI-versus-domestic divergences",
      description: `Return the latest ArthaGraph divergence cards: sectors where foreign portfolio flows and domestic mutual-fund flows point in opposite directions.

Each card includes the as-of month, six-month window, FPI net, domestic net, absorption ratio, direction, headline, subhead, and monthly series. Cards are sorted by newest month first, then by the largest FPI outflow.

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
          files.map(async (file) => {
            const raw = await client.getJson<unknown>(file.path);
            return { card: asDivergenceCard(raw, file.path), path: file.path };
          }),
        );

        loaded.sort((left, right) => {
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
    (value.license !== "GODL-India" &&
      value.license !== "Upstream-Attributed-NonCommercial-Research")
  ) {
    throw dataUnavailable("The published divergence card is malformed.", { path });
  }
  return value as unknown as DivergenceCardData;
}
