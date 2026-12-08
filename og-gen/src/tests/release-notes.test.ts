import { deepEqual, equal, ok } from "node:assert/strict";
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { loadInput } from "../data.js";
import {
  buildReleaseNotes,
  buildXThread,
  generateReleaseNotes,
  latestZScore,
  selectOutliers,
} from "../generate-release-notes.js";

const HERE = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(HERE, "../../..");
const FIXTURES = join(REPO_ROOT, "contracts", "fixtures", "api", "v1");

function tempDir(prefix: string): string {
  return mkdtempSync(join(tmpdir(), `arthagraph-${prefix}-`));
}

test("release notes include outliers, canonical links, checksums, flags, and warnings", () => {
  const bundle = loadInput(FIXTURES);
  ok(bundle.manifest !== null);
  const artifact = buildReleaseNotes(bundle, {
    siteUrl: "https://arthagraph.dev",
    source: bundle.source,
  });

  equal(artifact.outliers.length, 5);
  const families = new Set(artifact.outliers.map((outlier) => outlier.family));
  ok(families.has("Capital flow"));
  ok(families.has("Trade"));

  const markdown = artifact.markdown;
  ok(markdown.includes("# ArthaGraph data release notes"));
  ok(markdown.includes(bundle.manifest.data.release_id));
  ok(markdown.includes("## Top 5 capital-flow & trade outliers"));
  ok(markdown.includes("## Dataset checksums"));
  ok(markdown.includes("(F)"));
  ok(markdown.includes("(R)"));
  ok(markdown.includes("## Taxonomy and unit warnings"));
  ok(markdown.includes("hsn/29420090.json"));
  ok(markdown.includes("KGM → NOS"));
  ok(markdown.includes("## Ready-to-paste thread"));
  ok(markdown.includes("### X"));
  ok(markdown.includes("### LinkedIn"));
  ok(markdown.includes("https://arthagraph.dev/sectors/"));
  ok(markdown.includes("https://arthagraph.dev/trade/hsn/"));
  ok(!markdown.includes("NaN"));
  ok(!markdown.includes("undefined"));
  ok(!markdown.includes("Domestic flow"));
  ok(markdown.includes("market-wide"));

  for (const file of bundle.manifest.data.files) {
    ok(markdown.includes(file.sha256), `missing checksum for ${file.path}`);
    ok(markdown.includes(file.path), `missing dataset row for ${file.path}`);
  }

  for (const outlier of artifact.outliers) {
    ok(markdown.includes(outlier.link), `missing permalink for ${outlier.canonicalId}`);
  }
});

test("X thread stays within 280 characters per post and numbers every post", () => {
  const bundle = loadInput(FIXTURES);
  ok(bundle.manifest !== null);
  const outliers = selectOutliers(bundle, "https://arthagraph.dev");
  const posts = buildXThread(outliers, bundle.manifest.data, "https://arthagraph.dev");
  equal(posts.length, outliers.length + 2);
  posts.forEach((post, index) => {
    ok(post.length <= 280, `post ${index + 1} is ${post.length} characters: ${post}`);
    ok(post.startsWith(`${index + 1}/${posts.length} `));
  });
});

test("release-note generation is byte-identical and reports its own hash", async () => {
  const firstDir = tempDir("notes-a");
  const secondDir = tempDir("notes-b");
  try {
    const first = await generateReleaseNotes({
      inputDir: FIXTURES,
      notesPath: join(firstDir, "RELEASE_NOTES.md"),
      siteUrl: "https://arthagraph.dev",
    });
    const second = await generateReleaseNotes({
      inputDir: FIXTURES,
      notesPath: join(secondDir, "RELEASE_NOTES.md"),
      siteUrl: "https://arthagraph.dev",
    });
    equal(first.sha256, second.sha256);
    deepEqual(readFileSync(first.notesPath), readFileSync(second.notesPath));
    ok(first.outlierCount === 5);
    ok(first.warningCount > 0);
    equal(first.bytes, readFileSync(first.notesPath).length);
  } finally {
    rmSync(firstDir, { recursive: true, force: true });
    rmSync(secondDir, { recursive: true, force: true });
  }
});

test("a drift report overrides revision flags and adds warnings", async () => {
  const root = tempDir("drift");
  try {
    cpSync(FIXTURES, join(root, "api", "v1"), { recursive: true });
    writeFileSync(
      join(root, "api", "v1", "drift_report.json"),
      `${JSON.stringify(
        {
          revisions: [{ path: "sectors/chemicals.json", status: "revised" }],
          warnings: ["Synthetic drift warning"],
          unit_warnings: ["Synthetic unit warning"],
        },
        null,
        2,
      )}\n`,
    );
    const bundle = loadInput(join(root, "api", "v1"));
    const artifact = buildReleaseNotes(bundle, {
      siteUrl: "https://arthagraph.dev",
      source: bundle.source,
    });
    ok(artifact.markdown.includes("Synthetic drift warning"));
    ok(artifact.markdown.includes("Synthetic unit warning"));
    ok(artifact.markdown.includes("| `sectors/chemicals.json` | SectorSlice | 1 | 2.1 KB | (R) |"));
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test("latestZScore measures the newest point against the trailing mean", () => {
  equal(latestZScore([1, 2]), null);
  const steady = latestZScore([10, 10, 10, 10]);
  equal(steady, 0);
  const spike = latestZScore([10, 10, 10, 20]);
  ok(spike !== null && spike > 1);
});
