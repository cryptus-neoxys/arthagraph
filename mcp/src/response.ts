import type { LicenseId, ReleaseManifest } from "@arthagraph/contracts";
import type { CallToolResult, ContentBlock } from "@modelcontextprotocol/sdk/types.js";
import { z } from "zod";

import { type ReleaseSnapshot, snapshotFromManifest } from "./config.js";
import type { DataClient } from "./data-client.js";
import { toErrorBody } from "./errors.js";

export interface ToolMetadata {
  snapshot: ReleaseSnapshot;
  license: LicenseId[];
  source_url: string;
}

export interface ToolEnvelope<T> extends ToolMetadata {
  data: T;
}

/** Identifiers accepted by the contract, not a list of licenses used in any one release. */
export const LICENSE_IDS = [
  "DGCA-Website-Attributed-Reuse",
  "GODL-India",
  "Upstream-Attributed-NonCommercial-Research",
] as const satisfies readonly LicenseId[];

export const responseEnvelopeSchema = z.object({
  snapshot: z.object({
    release_id: z.string(),
    snapshot_date: z.string(),
    generated_at_utc: z.string(),
    pipeline_git_sha: z.string(),
    api_base_url: z.string(),
    data_url: z.string(),
  }),
  license: z.array(z.enum(LICENSE_IDS)),
  source_url: z.string(),
  data: z.unknown(),
});

export function success<T>(
  data: T,
  client: DataClient,
  manifest: ReleaseManifest,
  sourcePath: string,
  licenses: readonly LicenseId[] = manifest.licenses,
): CallToolResult {
  const envelope: ToolEnvelope<T> = {
    snapshot: snapshotFromManifest(manifest, client.baseUrl),
    license: uniqueLicenses(licenses),
    source_url: client.sourceUrl(sourcePath),
    data,
  };
  return {
    content: [{ type: "text", text: JSON.stringify(envelope, null, 2) }],
    structuredContent: envelope as unknown as Record<string, unknown>,
  };
}

export function failure(error: unknown): CallToolResult {
  const body = toErrorBody(error);
  const blocks: ContentBlock[] = [{ type: "text", text: JSON.stringify({ error: body }, null, 2) }];
  return {
    isError: true,
    content: blocks,
  };
}

function uniqueLicenses(licenses: readonly LicenseId[]): LicenseId[] {
  const seen = new Set<LicenseId>();
  const ordered: LicenseId[] = [];
  for (const license of licenses) {
    if (!seen.has(license)) {
      seen.add(license);
      ordered.push(license);
    }
  }
  return ordered;
}
