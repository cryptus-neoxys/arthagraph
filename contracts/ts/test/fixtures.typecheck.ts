import chemicalsDivergence from "../../fixtures/api/v1/divergence/chemicals.json";
import entityFixture from "../../fixtures/api/v1/entities/INE463A01038.json";
import hsnFixture from "../../fixtures/api/v1/hsn/29339990.json";
import latestRelease from "../../fixtures/api/v1/releases/latest.json";
import searchIndex from "../../fixtures/api/v1/search-index.json";
import chemicalsSector from "../../fixtures/api/v1/sectors/chemicals.json";
import type {
  DivergenceCardData,
  EntitySlice,
  HsnSlice,
  ReleaseManifest,
  SearchIndexFile,
  SectorSlice,
} from "../src/index.js";

/**
 * TypeScript widens every JSON string to `string`, so an imported fixture can
 * never directly `satisfies` a contract whose fields are literal unions such as
 * `SchemaVersion` or `LicenseId`. This mirror checks every key, nested shape,
 * array element, and nullable field, while widening only literal strings.
 */
type JsonShape<T> = T extends string
  ? string
  : T extends number | boolean | null
    ? T
    : T extends readonly (infer U)[]
      ? readonly JsonShape<U>[]
      : T extends object
        ? { readonly [K in keyof T]: JsonShape<T[K]> }
        : never;

/**
 * Check the fixture against `JsonShape<T>` at the call site, then restore the
 * contract's literal unions. Each export still ends in an explicit
 * `satisfies <Contract>` so the exact interface is named where it is asserted.
 */
function contractFixture<T>(value: JsonShape<T>): T {
  return value as T;
}

export const chemicalsSectorFixture = contractFixture<SectorSlice>(
  chemicalsSector,
) satisfies SectorSlice;
export const entitySliceFixture = contractFixture<EntitySlice>(entityFixture) satisfies EntitySlice;
export const hsnSliceFixture = contractFixture<HsnSlice>(hsnFixture) satisfies HsnSlice;
export const searchIndexFixture = contractFixture<SearchIndexFile>(
  searchIndex,
) satisfies SearchIndexFile;
export const latestReleaseFixture = contractFixture<ReleaseManifest>(
  latestRelease,
) satisfies ReleaseManifest;
export const chemicalsDivergenceFixture = contractFixture<DivergenceCardData>(
  chemicalsDivergence,
) satisfies DivergenceCardData;

// biome-ignore lint/complexity/noUselessEmptyExport: explicit module marker required for fixture typecheck.
export {};
