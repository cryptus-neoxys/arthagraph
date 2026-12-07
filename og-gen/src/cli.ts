import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { parseArgs } from "node:util";
import { generateOgCards } from "./generate-og.js";
import { generateReleaseNotes } from "./generate-release-notes.js";
import { invocationDir, repoRoot } from "./paths.js";

interface CliValues {
  readonly input: string;
  readonly out: string;
  readonly cache?: string;
  readonly notes: string;
  readonly site: string;
  readonly force: boolean;
}

function defaults(): CliValues {
  const root = repoRoot();
  const out = join(root, "web", "public", "og");
  return {
    input: join(root, "contracts", "fixtures", "api", "v1"),
    out,
    notes: join(out, "RELEASE_NOTES.md"),
    site: process.env.PUBLIC_SITE_URL?.trim() || "https://arthagraph.dev",
    force: false,
  };
}

function parseCli(argv: readonly string[]): CliValues | null {
  const defaultValues = defaults();
  const { values } = parseArgs({
    args: [...argv],
    options: {
      input: { type: "string", default: defaultValues.input },
      out: { type: "string", default: defaultValues.out },
      cache: { type: "string" },
      notes: { type: "string" },
      site: { type: "string", default: defaultValues.site },
      force: { type: "boolean", default: false },
      help: { type: "boolean", default: false },
    },
    strict: true,
  });
  if (values.help === true) return null;
  const base = invocationDir();
  const out = resolve(base, values.out);
  return {
    input: resolve(base, values.input),
    out,
    ...(values.cache === undefined ? {} : { cache: resolve(base, values.cache) }),
    notes: resolve(base, values.notes ?? join(out, "RELEASE_NOTES.md")),
    site: values.site,
    force: values.force,
  };
}

function help(): void {
  process.stdout.write(
    [
      "Usage: pnpm --filter @arthagraph/og-gen generate -- [options]",
      "  --input <dir>   Compiled JSON slices (default: contracts/fixtures/api/v1)",
      "  --out <dir>     PNG output directory (default: web/public/og)",
      "  --cache <file>  Cache path (default: <out>/.og-cache.json)",
      "  --notes <file>  Release notes path (default: <out>/RELEASE_NOTES.md)",
      "  --site <url>    Canonical site URL (default: PUBLIC_SITE_URL or https://arthagraph.dev)",
      "  --force         Re-render every card",
      "",
    ].join("\n"),
  );
}

export async function runCli(argv: readonly string[]): Promise<void> {
  const options = parseCli(argv);
  if (options === null) {
    help();
    return;
  }

  const cards = await generateOgCards({
    inputDir: options.input,
    outDir: options.out,
    ...(options.cache === undefined ? {} : { cachePath: options.cache }),
    force: options.force,
  });

  const notes = await generateReleaseNotes({
    inputDir: options.input,
    notesPath: options.notes,
    siteUrl: options.site,
  });

  process.stdout.write(
    `og-gen complete: ${cards.cards.length} cards (${cards.rendered} rendered, ${cards.skipped} cached) · ${notes.outlierCount} outliers · ${notes.warningCount} warnings\n`,
  );
}

const direct = process.argv[1];
if (direct !== undefined && pathToFileURL(direct).href === import.meta.url) {
  runCli(process.argv.slice(2)).catch((error: unknown) => {
    const message = error instanceof Error ? error.message : String(error);
    process.stderr.write(`og-gen: ${message}\n`);
    process.exitCode = 1;
  });
}
