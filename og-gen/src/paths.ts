import { existsSync } from "node:fs";
import { dirname, join, relative, sep } from "node:path";
import { fileURLToPath } from "node:url";

const MAX_WALK_UP = 12;

function walkUp(start: string, marker: string): string | null {
  let current = start;
  for (let depth = 0; depth < MAX_WALK_UP; depth += 1) {
    if (existsSync(join(current, marker))) return current;
    const parent = dirname(current);
    if (parent === current) return null;
    current = parent;
  }
  return null;
}

export function packageRoot(fromUrl: string = import.meta.url): string {
  const root = walkUp(dirname(fileURLToPath(fromUrl)), "package.json");
  if (root === null) {
    throw new Error(`Could not locate the og-gen package root from ${fromUrl}`);
  }
  return root;
}

export function repoRoot(fromUrl: string = import.meta.url): string {
  const root = walkUp(dirname(fileURLToPath(fromUrl)), "pnpm-workspace.yaml");
  if (root === null) {
    throw new Error(`Could not locate the repository root from ${fromUrl}`);
  }
  return root;
}

export function fontDir(): string {
  return join(packageRoot(), "fonts");
}

/**
 * Directory the user invoked the package script from. pnpm sets `INIT_CWD` to
 * the workspace root; falling back to `process.cwd()` keeps direct node runs
 * working.
 */
export function invocationDir(): string {
  const init = process.env.INIT_CWD;
  return init !== undefined && init.length > 0 ? init : process.cwd();
}

export function toPosixPath(value: string): string {
  return value.split(sep).join("/");
}

/** Stable, machine-independent label for build metadata. */
export function sourceLabel(inputDir: string): string {
  const fromRepo = relative(repoRoot(), inputDir);
  if (fromRepo !== "" && !fromRepo.startsWith("..")) {
    return toPosixPath(fromRepo);
  }
  const fromCwd = relative(process.cwd(), inputDir);
  if (fromCwd !== "" && !fromCwd.startsWith("..")) {
    return toPosixPath(fromCwd);
  }
  return toPosixPath(inputDir.replace(/^.*?\/contracts\//, "contracts/"));
}
