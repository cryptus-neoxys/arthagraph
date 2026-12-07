import { createReadStream, existsSync, statSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";

const WASM_ROUTE = "/wasm/duckdb-mvp.wasm";
const WASM_MODULE_PATH = "node_modules/@duckdb/duckdb-wasm/dist/duckdb-mvp.wasm";
const WORKER_ROUTE = "/explore/duckdb-browser-mvp.worker.js";
const WORKER_MODULE_PATH = "node_modules/@duckdb/duckdb-wasm/dist/duckdb-browser-mvp.worker.js";
const RANGE_PATTERN = /^bytes=(\d*)-(\d*)$/i;

/**
 * Resolve the pinned MVP binary without asking Vite to import it. Vite's `?url`
 * import would emit a 39 MiB copy into `dist/_astro/`, above Cloudflare's cap.
 */
function resolvePinnedFile(root, modulePath) {
  const candidates = [
    path.join(root, modulePath),
    path.resolve(process.cwd(), modulePath),
    path.resolve(process.cwd(), "web", modulePath),
  ];
  for (const candidate of candidates) {
    if (existsSync(candidate)) return candidate;
  }
  return createRequire(import.meta.url).resolve(
    `@duckdb/duckdb-wasm/dist/${path.basename(modulePath)}`,
  );
}

/** Parse a single-range `Range` header. Returns null when it is malformed. */
export function parseRange(header, size) {
  const match = RANGE_PATTERN.exec(header?.trim() ?? "");
  if (!match) return null;
  const [, rawStart, rawEnd] = match;
  let start;
  let end;
  if (rawStart === "") {
    if (rawEnd === "") return null;
    const suffix = Number(rawEnd);
    if (!Number.isInteger(suffix) || suffix <= 0) return null;
    start = Math.max(size - suffix, 0);
    end = size - 1;
  } else {
    start = Number(rawStart);
    end = rawEnd === "" ? size - 1 : Number(rawEnd);
  }
  if (!Number.isInteger(start) || !Number.isInteger(end) || start > end || start >= size) {
    return null;
  }
  return { start, end: Math.min(end, size - 1) };
}

/**
 * Dev-only middleware that serves the pinned DuckDB-WASM MVP binary from
 * `node_modules` at `/wasm/duckdb-mvp.wasm`. Production loads the same file
 * from R2, so no `.wasm` file is ever emitted into `web/dist/`.
 */
export default function duckdbWasmDevServer() {
  let wasmFile;
  let workerFile;
  return {
    name: "arthagraph:duckdb-wasm-dev",
    apply: "serve",
    configureServer(server) {
      wasmFile = resolvePinnedFile(server.config.root, WASM_MODULE_PATH);
      workerFile = resolvePinnedFile(server.config.root, WORKER_MODULE_PATH);
      server.middlewares.use((request, response, next) => {
        const pathname = (request.url ?? "").split("?")[0];
        if (pathname === WORKER_ROUTE) {
          if (request.method !== "GET" && request.method !== "HEAD") {
            response.statusCode = 405;
            response.setHeader("Allow", "GET, HEAD");
            response.end();
            return;
          }
          response.statusCode = 200;
          response.setHeader("Content-Type", "text/javascript; charset=utf-8");
          response.setHeader("Cache-Control", "no-store");
          if (request.method === "HEAD") {
            response.end();
            return;
          }
          const stream = createReadStream(workerFile);
          stream.on("error", (error) => {
            if (!response.headersSent) {
              response.statusCode = 500;
              response.setHeader("Content-Type", "text/plain; charset=utf-8");
              response.end("failed to read duckdb-browser-mvp.worker.js");
              return;
            }
            response.destroy(error);
          });
          response.on("close", () => stream.destroy());
          stream.pipe(response);
          return;
        }
        if (pathname !== WASM_ROUTE) {
          next();
          return;
        }
        if (request.method !== "GET" && request.method !== "HEAD") {
          response.statusCode = 405;
          response.setHeader("Allow", "GET, HEAD");
          response.end();
          return;
        }

        let size;
        try {
          size = statSync(wasmFile).size;
        } catch {
          response.statusCode = 404;
          response.setHeader("Content-Type", "text/plain; charset=utf-8");
          response.end("duckdb-mvp.wasm is not installed");
          return;
        }

        const rangeHeader = typeof request.headers.range === "string" ? request.headers.range : "";
        // Unknown range units must be ignored (HTTP 200), not treated as 416.
        const isByteRange = rangeHeader.trim().toLowerCase().startsWith("bytes=");
        const range = isByteRange ? parseRange(rangeHeader, size) : null;
        if (isByteRange && range === null) {
          response.statusCode = 416;
          response.setHeader("Content-Range", `bytes */${size}`);
          response.end();
          return;
        }

        const start = range?.start ?? 0;
        const end = range?.end ?? size - 1;
        response.statusCode = range ? 206 : 200;
        response.setHeader("Content-Type", "application/wasm");
        response.setHeader("Content-Length", String(end - start + 1));
        response.setHeader("Accept-Ranges", "bytes");
        response.setHeader("Cache-Control", "no-store");
        if (range) response.setHeader("Content-Range", `bytes ${start}-${end}/${size}`);
        if (request.method === "HEAD") {
          response.end();
          return;
        }
        const stream = createReadStream(wasmFile, { start, end });
        stream.on("error", (error) => {
          if (!response.headersSent) {
            response.statusCode = 500;
            response.setHeader("Content-Type", "text/plain; charset=utf-8");
            response.end("failed to read duckdb-mvp.wasm");
            return;
          }
          response.destroy(error);
        });
        response.on("close", () => stream.destroy());
        stream.pipe(response);
      });
    },
  };
}
