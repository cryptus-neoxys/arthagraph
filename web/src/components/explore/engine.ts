import * as duckdb from "@duckdb/duckdb-wasm";
import mvpWorkerUrl from "@duckdb/duckdb-wasm/dist/duckdb-browser-mvp.worker.js?url";
import localMvpWasmUrl from "@duckdb/duckdb-wasm/dist/duckdb-mvp.wasm?url";

import { MAX_CAPTURE_ROWS, PARQUET_FILES, type ParquetFile, PROD_WASM_BASE_URL } from "./config";
import { isNumericType, normalizeCell } from "./format";
import type { Cell, QueryExecution, WorkbenchEngine } from "./types";

const BUNDLES: duckdb.DuckDBBundles = {
  mvp: {
    // The EH binary is 34 MiB, over Cloudflare's 25 MiB asset cap. Production
    // loads the pinned MVP binary from R2; Vite serves the local copy in dev.
    mainModule: import.meta.env.DEV ? localMvpWasmUrl : `${PROD_WASM_BASE_URL}/duckdb-mvp.wasm`,
    mainWorker: mvpWorkerUrl,
  },
};

export async function createEngine(
  urls: Record<ParquetFile, readonly string[]>,
  onProgress: (message: string) => void,
): Promise<WorkbenchEngine> {
  onProgress("Selecting the DuckDB-WASM bundle…");
  const bundle = await duckdb.selectBundle(BUNDLES);
  if (!bundle.mainWorker) {
    throw new Error("DuckDB-WASM did not provide a worker bundle for this browser.");
  }

  const worker = new Worker(bundle.mainWorker);
  const logger = new duckdb.ConsoleLogger(duckdb.LogLevel.WARNING);
  const database = new duckdb.AsyncDuckDB(logger, worker);
  let connection: duckdb.AsyncDuckDBConnection | null = null;

  try {
    onProgress("Downloading the DuckDB-WASM engine…");
    await database.instantiate(bundle.mainModule, bundle.pthreadWorker, (progress) => {
      if (progress.bytesTotal > 0) {
        const percent = Math.min(
          100,
          Math.round((progress.bytesLoaded / progress.bytesTotal) * 100),
        );
        onProgress(`Downloading the DuckDB-WASM engine… ${percent}%`);
      }
    });

    // Range requests are mandatory: no silent full-file fallback. A HEAD probe
    // is unreliable on static hosts, so probe with a GET range instead.
    await database.open({
      path: ":memory:",
      filesystem: {
        reliableHeadRequests: false,
        allowFullHTTPReads: false,
      },
    });

    onProgress("Registering Parquet range readers…");
    const aliasesByTable = new Map<ParquetFile, string[]>();
    for (const file of PARQUET_FILES) {
      const fileUrls = urls[file];
      if (!fileUrls || fileUrls.length === 0) throw new Error(`Missing Parquet URL for ${file}.`);
      const relation = file.replace(/\.parquet$/, "");
      const aliases: string[] = [];
      for (const [index, url] of fileUrls.entries()) {
        const alias = `${relation}_${index}.parquet`;
        await database.registerFileURL(alias, url, duckdb.DuckDBDataProtocol.HTTP, false);
        aliases.push(alias);
      }
      aliasesByTable.set(file, aliases);
    }

    onProgress("Creating read-only relations…");
    connection = await database.connect();
    for (const file of PARQUET_FILES) {
      const relation = file.replace(/\.parquet$/, "");
      const aliases = aliasesByTable.get(file) ?? [];
      const list = aliases.map((alias) => `'${alias}'`).join(", ");
      await connection.query(
        `CREATE OR REPLACE VIEW ${relation} AS SELECT * FROM read_parquet([${list}]);`,
      );
    }

    const version = await database.getVersion();
    const openConnection = connection;
    let terminated = false;

    onProgress(`DuckDB ${version} ready.`);

    return {
      version,
      async query(sql: string): Promise<QueryExecution> {
        const started = performance.now();
        const table = await openConnection.query(sql);
        const elapsedMs = performance.now() - started;

        const columns = table.schema.fields.map((field) => {
          const type = String(field.type);
          return { name: field.name, type, numeric: isNumericType(type) };
        });

        const rowCount = table.numRows;
        const capturedRowCount = Math.min(rowCount, MAX_CAPTURE_ROWS);
        const rows: Cell[][] = [];

        for (let index = 0; index < capturedRowCount; index += 1) {
          const row = table.get(index) as Record<string, unknown> | null;
          rows.push(columns.map((column) => normalizeCell(row?.[column.name], column.type)));
        }

        return { columns, rows, rowCount, capturedRowCount, elapsedMs };
      },
      async terminate(): Promise<void> {
        if (terminated) return;
        terminated = true;
        await openConnection.close().catch(() => undefined);
        await database.terminate().catch(() => undefined);
      },
    };
  } catch (error) {
    if (connection) await connection.close().catch(() => undefined);
    await database.terminate().catch(() => undefined);
    throw error;
  }
}
