import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "astro/config";
import duckdbWasmDevServer from "./src/components/explore/vite-duckdb-wasm-dev.mjs";

const site = process.env.PUBLIC_SITE_URL?.trim() || "https://arthagraph.dev";

export default defineConfig({
  output: "static",
  site,
  trailingSlash: "always",
  devToolbar: { enabled: false },
  build: {
    format: "directory",
  },
  vite: {
    // Dev-only: serve the pinned DuckDB-WASM binary from node_modules instead of
    // letting Vite emit a 39 MiB copy into `dist/_astro/`.
    plugins: [tailwindcss(), duckdbWasmDevServer()],
  },
});
