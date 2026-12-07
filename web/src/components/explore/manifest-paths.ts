/**
 * Pure path rules for the explore island's Parquet manifest.
 *
 * Kept free of runtime imports so `node --test` can exercise the stable and
 * immutable snapshot layouts without a browser or a built site.
 */
export function selectParquetPaths(
  files: readonly string[],
  file: string,
  snapshotId: string | null,
): string[] {
  const relation = file.replace(/\.parquet$/, "");
  return files
    .filter((path) => path === `v1/${file}` || path.startsWith(`v1/${relation}/year=`))
    .map((path) =>
      snapshotId && path.startsWith("v1/") ? `v1/snapshots/${snapshotId}/${path.slice(3)}` : path,
    );
}

/** Join a `/v1` base with a manifest path that already starts with `v1/`. */
export function parquetPathToUrl(base: string, path: string): string {
  const prefix = "v1/";
  if (!path.startsWith(prefix)) {
    throw new Error(`Manifest Parquet path is outside /v1: ${path}`);
  }
  return `${base}/${path.slice(prefix.length)}`;
}
