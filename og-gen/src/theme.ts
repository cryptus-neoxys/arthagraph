import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fontDir } from "./paths.js";

/** Obsidian Terminal palette, shared with the Astro site. */
export const THEME = {
  canvas: "#09090B",
  surface: "#111114",
  hairline: "#27272A",
  ink: "#F4F4F5",
  inkMuted: "#A1A1AA",
  inkDim: "rgba(161, 161, 170, 0.55)",
  emerald: "#10B981",
  rose: "#F43F5E",
  amber: "#F59E0B",
  sky: "#38BDF8",
  emeraldTint: "rgba(16, 185, 129, 0.12)",
  roseTint: "rgba(244, 63, 94, 0.12)",
  amberTint: "rgba(245, 158, 11, 0.12)",
  skyTint: "rgba(56, 189, 248, 0.12)",
} as const;

export const RENDERER_VERSION = "1.0.1";

export interface LoadedFont {
  readonly name: string;
  readonly data: Buffer;
  readonly weight: 400 | 500 | 600 | 700 | 800;
  readonly style: "normal";
}

export interface LoadedFonts {
  readonly fonts: readonly LoadedFont[];
  /** SHA-256 over font bytes, palette, and renderer version. */
  readonly signature: string;
}

const FONT_FILES: ReadonlyArray<{
  readonly file: string;
  readonly name: string;
  readonly weight: LoadedFont["weight"];
}> = [
  { file: "Inter-Regular.ttf", name: "Inter", weight: 400 },
  { file: "Inter-Medium.ttf", name: "Inter", weight: 500 },
  { file: "Inter-SemiBold.ttf", name: "Inter", weight: 600 },
  { file: "Inter-Bold.ttf", name: "Inter", weight: 700 },
  { file: "Inter-ExtraBold.ttf", name: "Inter", weight: 800 },
  { file: "JetBrainsMono-Regular.ttf", name: "JetBrains Mono", weight: 400 },
  { file: "JetBrainsMono-Medium.ttf", name: "JetBrains Mono", weight: 500 },
  { file: "JetBrainsMono-Bold.ttf", name: "JetBrains Mono", weight: 700 },
];

let cachedFonts: LoadedFonts | null = null;

/**
 * Load the vendored fonts once. The generator never fetches a font over the
 * network, and the signature changes whenever the vendored bytes or palette do.
 */
export function loadFonts(directory: string = fontDir()): LoadedFonts {
  if (cachedFonts !== null && directory === fontDir()) return cachedFonts;

  const fonts: LoadedFont[] = [];
  const hash = createHash("sha256");
  hash.update(RENDERER_VERSION);
  hash.update(JSON.stringify(THEME));

  for (const entry of FONT_FILES) {
    const path = join(directory, entry.file);
    let data: Buffer;
    try {
      data = readFileSync(path);
    } catch {
      throw new Error(
        `Missing vendored font ${path}. Commit the open-source .ttf files in og-gen/fonts/.`,
      );
    }
    hash.update(entry.file);
    hash.update(data);
    fonts.push({ name: entry.name, data, weight: entry.weight, style: "normal" });
  }

  const loaded: LoadedFonts = { fonts, signature: hash.digest("hex") };
  if (directory === fontDir()) cachedFonts = loaded;
  return loaded;
}
