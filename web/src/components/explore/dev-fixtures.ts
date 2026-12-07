import flowsUrl from "../../../../contracts/fixtures/fact_institutional_flows.parquet?url";
import tradeUrl from "../../../../contracts/fixtures/fact_trade_hsn.parquet?url";
import provenanceUrl from "../../../../contracts/fixtures/meta_provenance.parquet?url";
import type { ParquetFile } from "./config";

/**
 * Development-only fixture URLs. This module is imported behind
 * `import.meta.env.DEV`; production builds resolve every table from R2.
 */
export const DEV_FIXTURE_URLS: Record<ParquetFile, string> = {
  "fact_institutional_flows.parquet": flowsUrl,
  "fact_trade_hsn.parquet": tradeUrl,
  "meta_provenance.parquet": provenanceUrl,
};
