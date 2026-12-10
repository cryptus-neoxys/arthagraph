import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { createServer as createHttpServer } from "node:http";
import { resolve } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import {
  getDefaultEnvironment,
  StdioClientTransport,
} from "@modelcontextprotocol/sdk/client/stdio.js";

import { callTool, fixtureApiRoot, fixtureReleaseId, readEnvelope } from "./helpers.js";

interface LocalDataServer {
  url: string;
  close: () => Promise<void>;
}

async function startLocalDataServer(): Promise<LocalDataServer> {
  const root = resolve(fixtureApiRoot());
  const server = createHttpServer((request, response) => {
    const pathname = new URL(request.url ?? "/", "http://127.0.0.1").pathname;
    const relative = pathname.replace(/^\/v1\//, "");
    const file = resolve(root, relative);
    if (!file.startsWith(root)) {
      response.writeHead(404);
      response.end("not found");
      return;
    }
    readFile(file)
      .then((body) => {
        response.writeHead(200, { "content-type": "application/json" });
        response.end(body);
      })
      .catch(() => {
        response.writeHead(404);
        response.end("not found");
      });
  });

  await new Promise<void>((resolveListen, rejectListen) => {
    server.once("error", rejectListen);
    server.listen(0, "127.0.0.1", () => resolveListen());
  });
  const address = server.address();
  if (!address || typeof address === "string") {
    throw new Error("fixture server did not bind a TCP port");
  }
  return {
    url: `http://127.0.0.1:${address.port}/v1`,
    close: () =>
      new Promise<void>((resolveClose, rejectClose) => {
        server.close((error) => (error ? rejectClose(error) : resolveClose()));
      }),
  };
}

test("stdio CLI serves tools and exits cleanly on SIGTERM", { timeout: 20_000 }, async () => {
  const local = await startLocalDataServer();
  const cliPath = fileURLToPath(new URL("../src/cli.js", import.meta.url));
  const transport = new StdioClientTransport({
    command: process.execPath,
    args: [cliPath],
    env: {
      ...getDefaultEnvironment(),
      ARTHAGRAPH_DATA_URL: local.url,
      ARTHAGRAPH_CACHE_DIR: "off",
    },
    stderr: "ignore",
  });
  const client = new Client({ name: "arthagraph-stdio-test", version: "1.0.0" });

  try {
    await client.connect(transport);
    const listed = await client.listTools();
    assert.equal(listed.tools.length, 5);

    const result = await callTool(client, "get_sector_flows", {
      sector_slug: "chemicals",
      months: 2,
    });
    const envelope = readEnvelope(result);
    assert.equal(envelope.snapshot.release_id, fixtureReleaseId());
    assert.equal(envelope.data.months_returned, 2);
    assert.equal(envelope.snapshot.data_url, local.url);

    const pid = transport.pid;
    assert.ok(pid, "the stdio transport must report the child pid");
    const closed = new Promise<void>((resolveClose) => {
      transport.onclose = () => resolveClose();
    });
    process.kill(pid, "SIGTERM");
    await Promise.race([
      closed,
      new Promise<never>((_, reject) =>
        setTimeout(() => reject(new Error("server did not exit after SIGTERM")), 5_000),
      ),
    ]);
  } finally {
    await client.close().catch(() => undefined);
    await local.close();
  }
});
