import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";

import { DEFAULT_DATA_URL, normalizeDataUrl, readServerConfig } from "./config.js";
import { DataClient, type DataClientOptions, type FetchLike } from "./data-client.js";
import { registerDivergenceTool } from "./tools/divergence.js";
import { registerEntityTool } from "./tools/entity.js";
import { registerHsnTool } from "./tools/hsn.js";
import { registerSearchTool } from "./tools/search.js";
import { registerSectorTool } from "./tools/sector.js";

export interface CreateServerOptions {
  /** Inject a prepared client, mainly for tests. */
  dataClient?: DataClient;
  dataUrl?: string;
  cacheDir?: string | null;
  cacheTtlMs?: number;
  requestTimeoutMs?: number;
  fetchImpl?: FetchLike;
  now?: () => number;
  name?: string;
  version?: string;
}

export const SERVER_INSTRUCTIONS = [
  "ArthaGraph exposes public Indian capital-flow and real-trade telemetry.",
  "All tools are read-only and read precompiled static JSON slices from a public HTTPS release prefix.",
  "Start with search_indian_economy to find sector slugs, ISINs, and HSN codes, then call the matching detail tool.",
  "Every response carries the release snapshot, license identifiers, and the source URL. Prefer the envelope metadata when citing a figure.",
].join("\n");

/**
 * Build the ArthaGraph stdio MCP server.
 *
 * Tool registration is synchronous and cheap; no slice is fetched until a tool
 * call arrives, so listing tools stays fast and offline-safe.
 */
export function createServer(options: CreateServerOptions = {}): McpServer {
  const client = options.dataClient ?? buildClient(options);
  const server = new McpServer(
    {
      name: options.name ?? "arthagraph-mcp-server",
      version: options.version ?? "0.1.0",
    },
    {
      instructions: SERVER_INSTRUCTIONS,
    },
  );

  registerSearchTool(server, client);
  registerSectorTool(server, client);
  registerEntityTool(server, client);
  registerHsnTool(server, client);
  registerDivergenceTool(server, client);

  return server;
}

function buildClient(options: CreateServerOptions): DataClient {
  const config = options.dataUrl === undefined ? readServerConfig() : null;
  const clientOptions: DataClientOptions = {
    baseUrl: normalizeDataUrl(options.dataUrl ?? config?.dataUrl ?? DEFAULT_DATA_URL),
    cacheDir: options.cacheDir === undefined ? config?.cacheDir : options.cacheDir,
    cacheTtlMs: options.cacheTtlMs ?? config?.cacheTtlMs,
    requestTimeoutMs: options.requestTimeoutMs ?? config?.requestTimeoutMs,
    fetchImpl: options.fetchImpl,
    now: options.now,
  };
  return new DataClient(clientOptions);
}
