import type { EntitySlice } from "@arthagraph/contracts";
import type { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";

import { type DataClient, isRecord } from "../data-client.js";
import { ArthagraphError, dataUnavailable, notFound } from "../errors.js";
import { failure, responseEnvelopeSchema, success } from "../response.js";
import { loadSearchIndex, normalizeLicenses, scoreEntries, takeRecentMonths } from "./shared.js";

const ISIN_PATTERN = /^[A-Z]{2}[A-Z0-9]{9}[0-9]$/;

export const entityInput = z
  .object({
    isin_or_symbol: z
      .string()
      .trim()
      .min(1)
      .max(64)
      .describe(
        "12-character ISIN (for example INE044A01036), NSE-style symbol (SUNPHARMA), or listed-company name (Sun Pharma).",
      ),
    months: z
      .number()
      .int()
      .min(1)
      .max(60)
      .default(24)
      .describe(
        "Trailing months of entity trade telemetry to return, between 1 and 60 (default 24).",
      ),
  })
  .strict();

export function registerEntityTool(server: McpServer, client: DataClient): void {
  server.registerTool(
    "get_entity_telemetry",
    {
      title: "Get listed-company trade telemetry",
      description: `Return one listed Indian company's registry identity, HSN exposure map, and monthly customs trade telemetry.

Accepts an ISIN, an NSE-style symbol, or a company name. Non-ISIN inputs are resolved through the published search index; prefer the ISIN when the company has a common name.

Reads entities/<ISIN>.json from the release pinned by ARTHAGRAPH_DATA_URL. Trade values are USD million. The series is bounded by the months argument (1-60, default 24).

Snapshot: the latest release manifest (release_id, snapshot_date, pipeline_git_sha).
License: entity metadata is ODbL-1.0 registry data; linked TradeStat telemetry is GODL-India.`,
      inputSchema: entityInput,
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
        const resolution = await resolveEntity(client, input.isin_or_symbol);
        let slice: EntitySlice;
        try {
          slice = await client.getJson(`entities/${resolution.isin}.json`, (value) =>
            asEntitySlice(value, resolution.isin),
          );
        } catch (error) {
          if (error instanceof ArthagraphError && error.code === "NOT_FOUND") {
            return failure(
              notFound(`No entity slice is published for ISIN ${resolution.isin}.`, {
                isin: resolution.isin,
                hint: "The search index and release manifest may disagree; retry after the next release.",
              }),
            );
          }
          throw error;
        }
        const manifest = await client.getManifest();
        const tradeTimeseries = takeRecentMonths(slice.trade_timeseries, input.months);

        return success(
          {
            ...slice,
            exposures: slice.exposures.slice(0, 100),
            trade_timeseries: tradeTimeseries,
            months_requested: input.months,
            months_returned: new Set(tradeTimeseries.map((point) => point.month)).size,
            resolution: {
              input: input.isin_or_symbol,
              isin: resolution.isin,
              matched_by: resolution.matched_by,
              matched_label: resolution.label,
            },
          },
          client,
          manifest,
          `entities/${resolution.isin}.json`,
          normalizeLicenses(slice.licenses, manifest.licenses),
        );
      } catch (error) {
        return failure(error);
      }
    },
  );
}

interface EntityResolution {
  isin: string;
  matched_by: "isin" | "search";
  label: string | null;
}

async function resolveEntity(client: DataClient, input: string): Promise<EntityResolution> {
  const upper = input.toUpperCase();
  if (ISIN_PATTERN.test(upper)) {
    return { isin: upper, matched_by: "isin", label: null };
  }

  const index = await loadSearchIndex(client);
  const entities = index.entries.filter((entry) => entry.kind === "entity");
  const ranked = scoreEntries(entities, input);
  const exact = ranked[0];

  if (exact) {
    if (!exact.entry.isin) {
      throw notFound("The matched entity has no ISIN in the search index.", {
        input,
        entity_id: exact.entry.id,
      });
    }
    return { isin: exact.entry.isin, matched_by: "search", label: exact.entry.label };
  }

  // NSE symbols are compact ("SUNPHARMA"); labels usually contain a space.
  const compactNeedle = compact(input);
  if (compactNeedle) {
    const compactMatch = entities.find((entry) => {
      const candidates = [entry.label, entry.subtitle, ...entry.keywords];
      return candidates.some((candidate) => compact(candidate).startsWith(compactNeedle));
    });
    if (compactMatch?.isin) {
      return { isin: compactMatch.isin, matched_by: "search", label: compactMatch.label };
    }
  }

  throw notFound(`No listed entity matched '${input}'.`, {
    input,
    hint: "Pass a 12-character ISIN, or search with search_indian_economy using kind='entity'.",
  });
}

function compact(value: string): string {
  return value.toLowerCase().replace(/[^a-z0-9]/g, "");
}

function asEntitySlice(value: unknown, isin: string): EntitySlice {
  if (
    !isRecord(value) ||
    typeof value.entity_id !== "string" ||
    typeof value.isin !== "string" ||
    typeof value.display_name !== "string" ||
    !Array.isArray(value.exposures) ||
    !Array.isArray(value.trade_timeseries) ||
    !Array.isArray(value.aliases)
  ) {
    throw dataUnavailable("The published entity slice is malformed.", {
      path: `entities/${isin}.json`,
    });
  }
  return value as unknown as EntitySlice;
}
