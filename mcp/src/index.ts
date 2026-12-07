import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";

/**
 * Build the ArthaGraph MCP server. Step 0 has no tools; read-only sector,
 * entity, HSN, and release tools land with the mcp-server worktree in Wave 1.
 */
export function createServer(): McpServer {
  return new McpServer({
    name: "arthagraph",
    version: "0.1.0",
  });
}
