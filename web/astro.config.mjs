import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "astro/config";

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
    plugins: [tailwindcss()],
  },
});
