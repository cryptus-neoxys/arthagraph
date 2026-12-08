import type { SectorSlice } from "@arthagraph/contracts";
import type { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";

import { type DataClient, isRecord } from "../data-client.js";
import { ArthagraphError, dataUnavailable, notFound } from "../errors.js";
import { failure, responseEnvelopeSchema, success } from "../response.js";
import { normalizeDivergenceCard } from "./divergence.js";
import { normalizeLicenses, takeRecentMonths } from "./shared.js";

export const sectorInput = z
  .object({
    sector_slug: z
      .string()
      .trim()
      .min(1)
      .max(64)
      .regex(/^[a-z0-9]+(?:-[a-z0-9]+)*$/, "sector_slug must be lowercase kebab-case")
      .describe(
        "Canonical sector slug from search_indian_economy, for example 'chemicals' or 'pharmaceuticals'.",
      ),
    months: z
      .number()
      .int()
      .min(1)
      .max(60)
      .default(24)
      .describe("Trailing months of flows to return, between 1 and 60 (default 24)."),
  })
  .strict();

export function registerSectorTool(server: McpServer, client: DataClient): void {
  server.registerTool(
    "get_sector_flows",
    {
      title: "Get sector capital flows",
      description: `Return one sector's monthly NSDL FPI series, shared AMFI market-wide equity context, trailing-twelve-month metrics, top mapped entities, and the latest divergence card.

AMFI publishes one market-wide equity MF series, not sector-level domestic flows. The \`amfi_net_inr_cr\` and \`amfi_aum_inr_cr\` fields are that shared series repeated for context; the divergence card does not claim a sector absorption ratio.

Reads sectors/<sector_slug>.json from the release pinned by ARTHAGRAPH_DATA_URL. The series is returned in INR crore and bounded to the requested trailing months.

Snapshot: the latest release manifest (release_id, snapshot_date, pipeline_git_sha).
License: NSDL and AMFI-derived fields are Upstream-Attributed-NonCommercial-Research; TradeStat fields are GODL-India. The response envelope lists the exact licenses for the slice.`,
      inputSchema: sectorInput,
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
        let slice: SectorSlice;
        try {
          slice = await client.getJson(`sectors/${input.sector_slug}.json`, (value) =>
            asSectorSlice(value, input.sector_slug),
          );
        } catch (error) {
          if (error instanceof ArthagraphError && error.code === "NOT_FOUND") {
            return failure(
              notFound(`No sector slice is published for '${input.sector_slug}'.`, {
                sector_slug: input.sector_slug,
                hint: "Use search_indian_economy with kind='sector' to list valid sector slugs.",
              }),
            );
          }
          throw error;
        }
        const manifest = await client.getManifest();
        const timeseries = takeRecentMonths(slice.timeseries, input.months);

        return success(
          {
            ...slice,
            timeseries,
            divergence:
              slice.divergence === null ? null : normalizeDivergenceCard(slice.divergence),
            notes: slice.notes.map(normalizeSectorNote),
            months_requested: input.months,
            months_returned: new Set(timeseries.map((point) => point.month)).size,
          },
          client,
          manifest,
          `sectors/${input.sector_slug}.json`,
          normalizeLicenses(slice.licenses, manifest.licenses),
        );
      } catch (error) {
        return failure(error);
      }
    },
  );
}

function asSectorSlice(value: unknown, slug: string): SectorSlice {
  if (
    !isRecord(value) ||
    typeof value.sector_id !== "string" ||
    typeof value.slug !== "string" ||
    typeof value.canonical_name !== "string" ||
    typeof value.as_of_month !== "string" ||
    !isRecord(value.metrics) ||
    !Array.isArray(value.timeseries) ||
    !Array.isArray(value.top_entities) ||
    !Array.isArray(value.notes)
  ) {
    throw dataUnavailable("The published sector slice is malformed.", {
      path: `sectors/${slug}.json`,
    });
  }
  return value as unknown as SectorSlice;
}

const LEGACY_AMFI_SECTOR_NOTE = /domestic flows use AMFI\s+monthly/i;

function normalizeSectorNote(note: string): string {
  return LEGACY_AMFI_SECTOR_NOTE.test(note)
    ? "AMFI domestic equity is market-wide, not sector-specific."
    : note;
}
