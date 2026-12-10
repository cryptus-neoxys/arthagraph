import { copyFile, mkdir, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "astro/config";
import { resolveEnvironment } from "../config/platform.mjs";
import { renderHeaders } from "./scripts/render-headers.mjs";
import duckdbWasmDevServer from "./src/components/explore/vite-duckdb-wasm-dev.mjs";

const platform = resolveEnvironment(undefined, process.env);
const site = platform.site_origin;

const DUCKDB_WORKER_MODULE = "@duckdb/duckdb-wasm/dist/duckdb-browser-mvp.worker.js";
const DUCKDB_WORKER_TARGET = path.join("explore", "duckdb-browser-mvp.worker.js");

/**
 * `?url` Vite imports emit the worker into `_astro/`, where the global CSP
 * applies. A dedicated worker enforces its own script response CSP, so copy the
 * pinned worker into `explore/` instead and let the `/explore/*` rules govern it.
 */
function duckdbWorkerAsset() {
  return {
    name: "arthagraph:duckdb-worker-asset",
    hooks: {
      "astro:build:done": async ({ dir, logger }) => {
        const distDir = fileURLToPath(dir);
        const source = createRequire(import.meta.url).resolve(DUCKDB_WORKER_MODULE);
        const target = path.join(distDir, DUCKDB_WORKER_TARGET);
        await mkdir(path.dirname(target), { recursive: true });
        await copyFile(source, target);
        await copyFile(
          fileURLToPath(new URL("./public/.assetsignore", import.meta.url)),
          path.join(distDir, ".assetsignore"),
        );
        await writeFile(
          path.join(distDir, "_headers"),
          renderHeaders({ r2Origin: platform.r2_base_url }),
          "utf8",
        );
        logger.info(`Copied DuckDB worker to /explore/duckdb-browser-mvp.worker.js`);
      },
    },
  };
}

export default defineConfig({
  output: "static",
  site,
  trailingSlash: "always",
  devToolbar: { enabled: false },
  integrations: [duckdbWorkerAsset()],
  build: {
    format: "directory",
  },
  vite: {
    define: {
      "import.meta.env.PUBLIC_R2_BASE_URL": JSON.stringify(platform.r2_base_url),
    },
    // Dev-only: serve the pinned DuckDB-WASM binary and worker from
    // node_modules instead of letting Vite emit copies into `dist/`.
    plugins: [tailwindcss(), duckdbWasmDevServer()],
  },
});
