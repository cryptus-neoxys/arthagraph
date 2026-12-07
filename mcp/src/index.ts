/**
 * Public entry point for `@arthagraph/mcp`.
 *
 * The package is a zero-server stdio MCP surface over the published ArthaGraph
 * static slices. Import `createServer` to embed the tools; run
 * `arthagraph-mcp` for the stdio transport.
 */

export {
  DEFAULT_CACHE_TTL_SECONDS,
  DEFAULT_DATA_URL,
  normalizeDataUrl,
  type ReleaseSnapshot,
  readServerConfig,
  type ServerConfig,
} from "./config.js";
export { DataClient, type DataClientOptions, type FetchLike } from "./data-client.js";
export {
  ArthagraphError,
  dataUnavailable,
  invalidInput,
  notFound,
  type ToolErrorBody,
  type ToolErrorCode,
  toErrorBody,
} from "./errors.js";
export {
  LICENSE_IDS,
  responseEnvelopeSchema,
  type ToolEnvelope,
  type ToolMetadata,
} from "./response.js";
export {
  type CreateServerOptions,
  createServer,
  SERVER_INSTRUCTIONS,
} from "./server.js";
