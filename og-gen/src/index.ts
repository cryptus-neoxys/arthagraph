/**
 * Programmatic surface for the build-time OG and release-notes generators.
 * Consumers should normally use `pnpm --filter @arthagraph/og-gen generate`.
 */

export {
  buildDefaultCard,
  buildDivergenceCard,
  buildEntityCard,
  buildHsnCard,
  buildSectorCard,
  planCards,
} from "./cards.js";
export { loadInput } from "./data.js";
export { generateOgCards, inspectPng, MAX_CARD_BYTES } from "./generate-og.js";
export type { Outlier } from "./generate-release-notes.js";
export {
  buildLinkedIn,
  buildReleaseNotes,
  buildXThread,
  generateReleaseNotes,
  selectOutliers,
} from "./generate-release-notes.js";
export { RENDERER_VERSION, THEME } from "./theme.js";
export type {
  CardModel,
  ChartModel,
  GenerateOgOptions,
  GenerateOgResult,
  GenerateReleaseNotesOptions,
  GenerateReleaseNotesResult,
  OgManifest,
} from "./types.js";
