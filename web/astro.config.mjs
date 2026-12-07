import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "astro/config";

export default defineConfig({
  output: "static",
  site: "https://arthagraph.dev",
  trailingSlash: "always",
  devToolbar: { enabled: false },
  build: {
    format: "directory",
  },
  vite: {
    plugins: [tailwindcss()],
  },
});
