import { existsSync, readFileSync } from "node:fs";
import { readFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";
import type { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import type { CallToolResult } from "@modelcontextprotocol/sdk/types.js";

import { DataClient, type DataClientOptions, type FetchLike } from "../src/data-client.js";
import { createServer } from "../src/index.js";

export const TEST_DATA_URL = "https://data.test/v1";

export function repoRoot(): string {
  let current = dirname(fileURLToPath(import.meta.url));
  for (let depth = 0; depth < 8; depth += 1) {
    if (existsSync(join(current, "contracts", "fixtures", "api", "v1"))) {
      return current;
    }
    const parent = dirname(current);
    if (parent === current) {
      break;
    }
    current = parent;
  }
  throw new Error("could not locate the repository root from the MCP tests");
}

export function fixtureApiRoot(): string {
  return join(repoRoot(), "contracts", "fixtures", "api", "v1");
}

export function fixtureReleaseId(): string {
  const manifest = JSON.parse(
    readFileSync(join(fixtureApiRoot(), "releases", "latest.json"), "utf8"),
  ) as { release_id: string };
  return manifest.release_id;
}

export interface FixtureFetch extends FetchLike {
  calls: string[];
}

/** A fetch mock that serves files from `contracts/fixtures/api/v1`. */
export function createFixtureFetch(root = fixtureApiRoot()): FixtureFetch {
  const calls: string[] = [];
  const fetchImpl = async (input: string | URL | Request): Promise<Response> => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    calls.push(url);
    const pathname = new URL(url).pathname;
    const relative = pathname.replace(/^\/+/, "").replace(/^v1\//, "");
    const file = resolve(root, relative);
    if (!file.startsWith(resolve(root))) {
      return new Response("not found", { status: 404 });
    }
    try {
      const body = await readFile(file, "utf8");
      return new Response(body, {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    } catch {
      return new Response("not found", { status: 404 });
    }
  };
  return Object.assign(fetchImpl, { calls });
}

export interface TestHarness {
  server: McpServer;
  client: Client;
  fetch: FetchLike;
}

export async function startServer(options: Partial<DataClientOptions> = {}): Promise<TestHarness> {
  const fetchImpl = options.fetchImpl ?? createFixtureFetch();
  const client = new DataClient({
    baseUrl: TEST_DATA_URL,
    cacheDir: null,
    cacheTtlMs: 0,
    ...options,
    fetchImpl,
  });
  const server = createServer({ dataClient: client });
  const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair();
  await server.connect(serverTransport);
  const mcpClient = new Client({ name: "arthagraph-test-client", version: "1.0.0" });
  await mcpClient.connect(clientTransport);
  return { server, client: mcpClient, fetch: fetchImpl };
}

export interface ToolResultLike {
  [key: string]: unknown;
  isError?: boolean;
  structuredContent?: unknown;
  content?: Array<{ type: string; text?: string }>;
}

/** Normalize the SDK's compatibility result union to a plain CallToolResult. */
export async function callTool(
  client: Client,
  name: string,
  args: Record<string, unknown> = {},
): Promise<CallToolResult> {
  return (await client.callTool({ name, arguments: args })) as CallToolResult;
}

export function textContent(result: unknown): string {
  const blocks = (result as ToolResultLike).content;
  const block = blocks?.find((item) => item.type === "text");
  if (block?.type !== "text" || typeof block.text !== "string") {
    throw new Error("tool result has no text content");
  }
  return block.text;
}

export interface EnvelopeShape {
  snapshot: {
    release_id: string;
    snapshot_date: string;
    generated_at_utc: string;
    pipeline_git_sha: string;
    api_base_url: string;
    data_url: string;
  };
  license: string[];
  source_url: string;
  data: Record<string, unknown>;
}

export function readEnvelope(result: unknown): EnvelopeShape {
  const toolResult = result as ToolResultLike;
  if (toolResult.isError) {
    throw new Error(`expected success, got tool error: ${textContent(toolResult)}`);
  }
  if (!toolResult.structuredContent) {
    throw new Error("tool result has no structuredContent");
  }
  return toolResult.structuredContent as EnvelopeShape;
}

export interface ErrorShape {
  code: string;
  message: string;
  details?: Record<string, unknown>;
}

export function readError(result: unknown): ErrorShape {
  const toolResult = result as ToolResultLike;
  if (!toolResult.isError) {
    throw new Error(`expected a tool error, got success: ${textContent(toolResult)}`);
  }
  const parsed = JSON.parse(textContent(toolResult)) as { error?: ErrorShape };
  if (!parsed.error) {
    throw new Error(`tool error is not structured: ${textContent(result)}`);
  }
  return parsed.error;
}
