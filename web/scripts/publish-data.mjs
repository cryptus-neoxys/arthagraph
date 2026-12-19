/**
 * Publish the build-time JSON slices as static files under public/api/v1 so the
 * site, search palette, and external consumers share one origin.
 *
 * Runs before `astro dev` and `astro build`. The directory is generated output
 * and is gitignored; PUBLIC_DATA_DIR may point at a pipeline release.
 */
import { cpSync, existsSync, mkdirSync, readdirSync, realpathSync, rmSync } from "node:fs";
import path from "node:path";

import { PATHS } from "../../config/platform.mjs";

const webRoot = process.cwd();
const configured = process.env.PUBLIC_DATA_DIR?.trim();
const candidates = configured
  ? [path.isAbsolute(configured) ? configured : path.resolve(webRoot, configured)]
  : [
      path.resolve(webRoot, "../contracts/fixtures/api/v1"),
      path.resolve(webRoot, "contracts/fixtures/api/v1"),
    ];

const source = candidates.find((candidate) => existsSync(candidate));
if (!source) {
  console.error(
    `[web] Public data directory not found. Tried:\n${candidates.map((entry) => `  - ${entry}`).join("\n")}`,
  );
  process.exit(1);
}

const activityPreview = process.env.ARTHAGRAPH_ACTIVITY_PREVIEW_DIR?.trim();
if (activityPreview && existsSync(activityPreview)) {
  const publicRoot = realpathSync(source);
  const privateRoot = realpathSync(activityPreview);
  const contains = (parent, child) => {
    const relative = path.relative(parent, child);
    return relative === "" || (!path.isAbsolute(relative) && relative.split(path.sep)[0] !== "..");
  };
  if (contains(publicRoot, privateRoot) || contains(privateRoot, publicRoot)) {
    console.error("[web] Private activity inputs must not overlap PUBLIC_DATA_DIR.");
    process.exit(1);
  }
}

const required = ["search-index.json", "releases/latest.json"];
for (const relative of required) {
  if (!existsSync(path.join(source, relative))) {
    console.error(`[web] Missing required slice: ${relative} in ${source}`);
    process.exit(1);
  }
}

const destination = path.join(webRoot, "public", ...PATHS.api.split("/").filter(Boolean));
rmSync(destination, { recursive: true, force: true });
mkdirSync(destination, { recursive: true });

function copyJsonTree(from, to) {
  let copied = 0;
  mkdirSync(to, { recursive: true });
  for (const entry of readdirSync(from, { withFileTypes: true })) {
    const sourcePath = path.join(from, entry.name);
    const destinationPath = path.join(to, entry.name);
    // Phase 2 activity is a local-only preview, never a public API dataset.
    if (from === source && entry.name === "activity") continue;
    if (entry.isDirectory()) {
      copied += copyJsonTree(sourcePath, destinationPath);
    } else if (entry.isFile() && entry.name.endsWith(".json")) {
      cpSync(sourcePath, destinationPath);
      copied += 1;
    }
  }
  return copied;
}

const count = copyJsonTree(source, destination);
console.log(
  `[web] Published ${count} JSON slices under ${PATHS.api} from ${source} to ${destination}.`,
);
