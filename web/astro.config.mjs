import { defineConfig } from "astro/config";

export default defineConfig({
  output: "static",
  site: "https://arthagraph.dev",
  build: {
    format: "directory",
  },
});
