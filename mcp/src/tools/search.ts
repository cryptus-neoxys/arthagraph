import type { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";

import type { DataClient } from "../data-client.js";
import { failure, responseEnvelopeSchema, success } from "../response.js";
import { loadSearchIndex, scoreEntries } from "./shared.js";

export const searchInput = z
  .object({
    query: z
      .string()
      .trim()
      .min(2, "query must be at least 2 characters")
      .max(120, "query must be at most 120 characters")
      .describe(
        "Free-text query matched against sector names, company names, ISINs, HSN codes, and registry keywords. Examples: 'chemicals', 'Sun Pharma', '29339990', 'INE044A01036'.",
      ),
    kind: z
      .enum(["sector", "entity", "hsn"])
      .optional()
      .describe("Optional result filter: sector, entity, or hsn."),
    limit: z
      .number()
      .int()
      .min(1)
      .max(25)
      .default(10)
      .describe("Maximum results to return, between 1 and 25 (default 10)."),
    offset: z
      .number()
      .int()
      .min(0)
      .max(200)
      .default(0)
      .describe("Number of ranked results to skip for pagination (default 0)."),
  })
  .strict();

export function registerSearchTool(server: McpServer, client: DataClient): void {
  server.registerTool(
    "search_indian_economy",
    {
      title: "Search Indian economy sectors, companies, and HSN codes",
      description: `Search ArthaGraph's precompiled index of Indian sectors, listed companies, and eight-digit HSN codes.

Returns ranked entries with id, kind, label, subtitle, href, keywords, sector_ids, isin, hsn_code, and a relevance score. Pass a returned sector slug to get_sector_flows, an ISIN to get_entity_telemetry, or an HSN code to get_trade_hsn. Results are bounded to 25 per page.

Snapshot: reads search-index.json from the release pinned by ARTHAGRAPH_DATA_URL (default https://pub-0330868ba7d241258cc9e2e95fd51fab.r2.dev/api/v1).
License: registry metadata is ODbL-1.0; sectors may link to NSDL/AMFI (Upstream-Attributed-NonCommercial-Research) and TradeStat (GODL-India) slices.`,
      inputSchema: searchInput,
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
        const index = await loadSearchIndex(client);
        const manifest = await client.getManifest();
        const eligible = input.kind
          ? index.entries.filter((entry) => entry.kind === input.kind)
          : index.entries;
        const ranked = scoreEntries(eligible, input.query);
        const page = ranked.slice(input.offset, input.offset + input.limit);
        const hasMore = input.offset + page.length < ranked.length;

        return success(
          {
            query: input.query,
            kind: input.kind ?? null,
            total: ranked.length,
            count: page.length,
            offset: input.offset,
            results: page.map(({ entry, score }) => ({ ...entry, score })),
            has_more: hasMore,
            next_offset: hasMore ? input.offset + page.length : null,
          },
          client,
          manifest,
          "search-index.json",
        );
      } catch (error) {
        return failure(error);
      }
    },
  );
}
