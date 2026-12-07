import { MAX_RENDER_ROWS, PARQUET_FILES } from "./config";
import { displayCell, formatCount, formatDuration, shortType, toCsv, toJson } from "./format";
import { cliHeredocDelimiter } from "./heredoc";
import { DEFAULT_PRESET, PRESETS } from "./presets";
import { resolveSources } from "./sources";
import type { QueryResult, ResolvedSources, WorkbenchEngine } from "./types";
import { buildShareUrl, readSqlFromLocation, syncSqlUrl } from "./url-state";

const EMPTY_TITLE = "Engine is cold.";
const EMPTY_COPY =
  "Pick a preset or press Run. DuckDB-WASM is fetched only when you execute a query.";

function requireElement<T extends Element>(root: ParentNode, selector: string): T {
  const element = root.querySelector<T>(selector);
  if (!element) throw new Error(`Explore workbench is missing ${selector}`);
  return element;
}

function describeError(error: unknown): string {
  if (error instanceof Error) return error.message;
  if (typeof error === "string") return error;
  try {
    return JSON.stringify(error);
  } catch {
    return "Unknown error";
  }
}

async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

function setButtonFeedback(button: HTMLButtonElement, label: string): void {
  if (!button.dataset.label) button.dataset.label = button.textContent ?? "";
  button.textContent = label;
  window.setTimeout(() => {
    if (button.dataset.label) button.textContent = button.dataset.label;
  }, 1_600);
}

export async function mountWorkbench(root: HTMLElement): Promise<void> {
  const editor = requireElement<HTMLTextAreaElement>(root, "[data-wb-editor]");
  const gutter = requireElement<HTMLElement>(root, "[data-wb-gutter]");
  const runButton = requireElement<HTMLButtonElement>(root, "[data-wb-run]");
  const runLabel = requireElement<HTMLElement>(root, "[data-wb-run-label]");
  const clearButton = requireElement<HTMLButtonElement>(root, "[data-wb-clear]");
  const shareButton = requireElement<HTMLButtonElement>(root, "[data-wb-share]");
  const copyCliButton = requireElement<HTMLButtonElement>(root, "[data-wb-copy-cli]");
  const cliOutput = requireElement<HTMLElement>(root, "[data-wb-cli]");
  const engineChip = requireElement<HTMLElement>(root, "[data-wb-engine]");
  const engineLabel = requireElement<HTMLElement>(root, "[data-wb-engine-label]");
  const statusNode = requireElement<HTMLElement>(root, "[data-wb-status]");
  const timerNode = requireElement<HTMLElement>(root, "[data-wb-timer]");
  const rowCountNode = requireElement<HTMLElement>(root, "[data-wb-rowcount]");
  const resultsBody = requireElement<HTMLElement>(root, "[data-wb-results]");
  const emptyState = requireElement<HTMLElement>(root, "[data-wb-empty]");
  const preview = requireElement<HTMLElement>(root, "[data-wb-preview]");
  const emptyTitle = requireElement<HTMLElement>(root, "[data-wb-empty-title]");
  const emptyCopy = requireElement<HTMLElement>(root, "[data-wb-empty-copy]");
  const errorBox = requireElement<HTMLElement>(root, "[data-wb-error]");
  const errorMessage = requireElement<HTMLElement>(root, "[data-wb-error-message]");
  const tableWrap = requireElement<HTMLElement>(root, "[data-wb-table-wrap]");
  const limitNote = requireElement<HTMLElement>(root, "[data-wb-limit-note]");
  const liveRegion = requireElement<HTMLElement>(root, "[data-wb-live]");
  const csvButton = requireElement<HTMLButtonElement>(root, '[data-wb-export="csv"]');
  const jsonButton = requireElement<HTMLButtonElement>(root, '[data-wb-export="json"]');
  const presetButtons = Array.from(root.querySelectorAll<HTMLButtonElement>("[data-wb-preset]"));

  const configuredBase = root.dataset.parquetBase ?? "";

  let engine: WorkbenchEngine | null = null;
  let engineBoot: Promise<WorkbenchEngine> | null = null;
  let sourcesPromise: Promise<ResolvedSources> | null = null;
  let running = false;
  let latestResult: QueryResult | null = null;
  let activePresetId: string | null = DEFAULT_PRESET.id;
  let urlTimer: number | null = null;

  function getSources(): Promise<ResolvedSources> {
    if (!sourcesPromise) {
      const pending = resolveSources(configuredBase).catch((error: unknown) => {
        sourcesPromise = null;
        throw error;
      });
      sourcesPromise = pending;
    }
    return sourcesPromise;
  }

  function setStatus(message: string): void {
    statusNode.textContent = message;
  }

  function announce(message: string): void {
    liveRegion.textContent = "";
    window.requestAnimationFrame(() => {
      liveRegion.textContent = message;
    });
  }

  function setEngineState(state: "cold" | "loading" | "ready" | "error", label: string): void {
    engineChip.dataset.state = state;
    engineLabel.textContent = label;
  }

  function syncGutter(): void {
    const lineCount = editor.value.split("\n").length;
    const lineNumbers = Array.from({ length: lineCount }, (_, index) => String(index + 1)).join(
      "\n",
    );
    if (gutter.textContent !== lineNumbers) gutter.textContent = lineNumbers;
    gutter.scrollTop = editor.scrollTop;
  }

  function markActivePreset(presetId: string | null): void {
    activePresetId = presetId;
    for (const button of presetButtons) {
      const active = button.dataset.presetId === presetId;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", String(active));
    }
  }

  function setTimer(text: string): void {
    timerNode.textContent = text;
  }

  function setRowCount(rowCount: number | null): void {
    rowCountNode.textContent =
      rowCount === null ? "— rows" : `${formatCount(rowCount)} ${rowCount === 1 ? "row" : "rows"}`;
  }

  function syncExportButtons(): void {
    const enabled = latestResult !== null && latestResult.columns.length > 0 && !running;
    csvButton.disabled = !enabled;
    jsonButton.disabled = !enabled;
  }

  function setBusy(busy: boolean): void {
    running = busy;
    if (busy) {
      preview.hidden = true;
      emptyState.hidden = true;
    }
    runButton.disabled = busy;
    runButton.setAttribute("aria-busy", String(busy));
    runLabel.textContent = busy ? "Running…" : "Run";
    clearButton.disabled = busy;
    for (const button of presetButtons) button.disabled = busy;
    resultsBody.setAttribute("aria-busy", String(busy));
    resultsBody.classList.toggle("is-busy", busy);
    syncExportButtons();
  }

  function hideError(): void {
    errorBox.hidden = true;
    errorMessage.textContent = "";
  }

  function showError(error: unknown): void {
    errorMessage.textContent = describeError(error);
    errorBox.hidden = false;
    preview.hidden = true;
    emptyState.hidden = true;
    tableWrap.hidden = true;
    tableWrap.replaceChildren();
    limitNote.hidden = true;
  }

  function resetResults(): void {
    latestResult = null;
    preview.hidden = true;
    tableWrap.replaceChildren();
    tableWrap.hidden = true;
    limitNote.hidden = true;
    limitNote.textContent = "";
    emptyState.hidden = false;
    emptyTitle.textContent = engine ? "Ready for another query." : EMPTY_TITLE;
    emptyCopy.textContent = engine
      ? "Write SQL above or pick another preset. The engine stays warm for this page session."
      : EMPTY_COPY;
    setTimer("—");
    setRowCount(null);
    syncExportButtons();
  }

  function buildTable(result: QueryResult): HTMLTableElement {
    const table = document.createElement("table");
    table.className = "result-table";

    const caption = document.createElement("caption");
    caption.className = "sr-only";
    caption.textContent = `Query result: ${formatCount(result.rowCount)} rows, ${result.columns.length} columns.`;
    table.append(caption);

    const head = document.createElement("thead");
    const headRow = document.createElement("tr");
    const indexHead = document.createElement("th");
    indexHead.scope = "col";
    indexHead.className = "row-index";
    indexHead.textContent = "#";
    headRow.append(indexHead);

    for (const column of result.columns) {
      const cell = document.createElement("th");
      cell.scope = "col";
      if (column.numeric) cell.classList.add("is-numeric");

      const name = document.createElement("span");
      name.className = "column-name";
      name.textContent = column.name;
      const type = document.createElement("span");
      type.className = "column-type";
      type.textContent = shortType(column.type);
      cell.append(name, document.createTextNode(" "), type);
      headRow.append(cell);
    }
    head.append(headRow);
    table.append(head);

    const body = document.createElement("tbody");
    if (result.rows.length === 0) {
      const row = document.createElement("tr");
      const cell = document.createElement("td");
      cell.colSpan = result.columns.length + 1;
      cell.className = "empty-row";
      cell.textContent = "No rows returned.";
      row.append(cell);
      body.append(row);
    } else {
      result.rows.slice(0, MAX_RENDER_ROWS).forEach((values, rowIndex) => {
        const row = document.createElement("tr");
        const indexCell = document.createElement("td");
        indexCell.className = "row-index";
        indexCell.textContent = String(rowIndex + 1);
        row.append(indexCell);

        result.columns.forEach((column, columnIndex) => {
          const value = values[columnIndex] ?? null;
          const cell = document.createElement("td");
          if (column.numeric) cell.classList.add("is-numeric");
          if (value === null) cell.classList.add("is-null");
          const text = displayCell(value);
          cell.textContent = text;
          cell.title = text;
          row.append(cell);
        });
        body.append(row);
      });
    }
    table.append(body);
    return table;
  }

  function renderResult(result: QueryResult): void {
    hideError();
    preview.hidden = true;
    if (result.columns.length === 0) {
      latestResult = result;
      tableWrap.hidden = true;
      tableWrap.replaceChildren();
      limitNote.hidden = true;
      emptyState.hidden = false;
      emptyTitle.textContent = "Statement executed.";
      emptyCopy.textContent = "DuckDB returned no result set for this statement.";
      syncExportButtons();
      return;
    }

    emptyState.hidden = true;
    tableWrap.replaceChildren(buildTable(result));
    tableWrap.hidden = false;

    const shown = Math.min(result.rows.length, MAX_RENDER_ROWS);
    if (result.rowCount > shown) {
      limitNote.textContent =
        result.rowCount > result.capturedRowCount
          ? `Showing the first ${formatCount(shown)} of ${formatCount(result.rowCount)} rows. Export captures the first ${formatCount(result.capturedRowCount)}.`
          : `Showing the first ${formatCount(shown)} of ${formatCount(result.rowCount)} rows.`;
      limitNote.hidden = false;
    } else {
      limitNote.hidden = true;
      limitNote.textContent = "";
    }
    syncExportButtons();
  }

  function ensureEngine(): Promise<WorkbenchEngine> {
    if (engine) return Promise.resolve(engine);
    if (engineBoot) return engineBoot;

    const attempt = (async () => {
      setEngineState("loading", "booting engine");
      const sources = await getSources();
      setStatus(
        sources.local
          ? "Opening local fixture Parquet…"
          : "Opening published Parquet over HTTP range…",
      );
      const { createEngine } = await import("./engine");
      const created = await createEngine(sources.urls, (message) => setStatus(message));
      engine = created;
      setEngineState("ready", `duckdb ${created.version}`);
      return created;
    })();

    engineBoot = attempt;
    void attempt.catch(() => {
      if (engineBoot === attempt) engineBoot = null;
      setEngineState("error", "engine error");
    });
    return attempt;
  }

  async function runQuery(sql: string, presetId: string | null): Promise<void> {
    if (running) return;
    const text = sql.trim();
    if (!text) {
      setStatus("Enter a query first.");
      editor.focus();
      return;
    }

    setBusy(true);
    hideError();
    latestResult = null;
    setTimer("—");
    setRowCount(null);
    setStatus("Preparing query…");

    try {
      const active = await ensureEngine();
      setStatus("Running query…");
      const result = await active.query(text);
      latestResult = result;
      markActivePreset(presetId);
      renderResult(result);
      setTimer(formatDuration(result.elapsedMs));
      setRowCount(result.rowCount);
      setStatus(
        `Query finished · ${formatCount(result.rowCount)} rows · ${formatDuration(result.elapsedMs)}`,
      );
      announce(
        `Query finished. ${formatCount(result.rowCount)} rows and ${result.columns.length} columns returned in ${formatDuration(result.elapsedMs)}.`,
      );
      void syncSqlUrl(text).catch(() => undefined);
    } catch (error) {
      latestResult = null;
      showError(error);
      setStatus("Query failed.");
      announce("Query failed.");
    } finally {
      setBusy(false);
    }
  }

  function buildCurrentCli(sources: ResolvedSources): string {
    const views = PARQUET_FILES.map((file) => {
      const relation = file.replace(/\.parquet$/, "");
      const list = sources.urls[file].map((url) => `'${url}'`).join(", ");
      return `CREATE OR REPLACE VIEW ${relation} AS SELECT * FROM read_parquet([${list}]);`;
    }).join("\n");
    let query = editor.value.trim().replace(/;+\s*$/, "");
    for (const file of PARQUET_FILES) {
      const list = sources.urls[file].map((url) => `'${url}'`).join(", ");
      query = query.replaceAll(`read_parquet('${file}')`, `read_parquet([${list}])`);
    }
    const delimiter = cliHeredocDelimiter(query);
    return [
      `duckdb :memory: <<'${delimiter}'`,
      "INSTALL httpfs;",
      "LOAD httpfs;",
      "SET TimeZone = 'UTC';",
      views,
      "",
      query.length > 0 ? `${query};` : "-- write a query above",
      delimiter,
    ].join("\n");
  }

  async function refreshCli(): Promise<void> {
    try {
      const sources = await getSources();
      cliOutput.textContent = buildCurrentCli(sources);
    } catch (error) {
      cliOutput.textContent = `Could not resolve Parquet URLs.\n${describeError(error)}`;
    }
  }

  function scheduleUrlSync(): void {
    if (urlTimer !== null) window.clearTimeout(urlTimer);
    urlTimer = window.setTimeout(() => {
      urlTimer = null;
      void syncSqlUrl(editor.value).catch(() => undefined);
    }, 600);
  }

  function clearActivePresetIfEdited(): void {
    if (!activePresetId) return;
    const active = PRESETS.find((preset) => preset.id === activePresetId);
    if (!active || active.sql !== editor.value) {
      activePresetId = null;
      markActivePreset(null);
    }
  }

  async function hydrateFromUrl(): Promise<void> {
    try {
      const shared = await readSqlFromLocation();
      if (!shared) return;
      editor.value = shared;
      syncGutter();
      const matching = PRESETS.find((preset) => preset.sql.trim() === shared.trim());
      activePresetId = matching ? matching.id : null;
      markActivePreset(activePresetId);
      preview.hidden = true;
      emptyState.hidden = false;
      emptyTitle.textContent = "Shared query loaded.";
      emptyCopy.textContent =
        "The SQL is loaded from ?sql=. Press Run to fetch the engine and execute it.";
      setStatus("Shared SQL loaded from ?sql=. Press Run to execute.");
      void refreshCli();
    } catch {
      setStatus("Could not decode ?sql=; starting from the default preset.");
    }
  }

  function exportResult(format: "csv" | "json"): void {
    if (!latestResult) return;
    const columns = latestResult.columns;
    const rows = latestResult.rows;
    const content = format === "csv" ? toCsv(columns, rows) : toJson(columns, rows);
    const type = format === "csv" ? "text/csv;charset=utf-8" : "application/json;charset=utf-8";
    const blob = new Blob([content], { type });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `arthagraph-${activePresetId ?? "query"}.${format}`;
    document.body.append(anchor);
    anchor.click();
    anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 0);
    setStatus(
      `Downloaded ${format.toUpperCase()} · ${formatCount(rows.length)} rows${latestResult.rowCount > rows.length ? ` of ${formatCount(latestResult.rowCount)}` : ""}.`,
    );
  }

  editor.value = DEFAULT_PRESET.sql;
  activePresetId = DEFAULT_PRESET.id;
  markActivePreset(activePresetId);
  syncGutter();
  syncExportButtons();
  setEngineState("cold", "engine cold");
  setStatus("Engine cold · DuckDB-WASM loads on the first run.");
  setRowCount(null);
  setTimer("—");
  void refreshCli();

  await hydrateFromUrl();

  runButton.addEventListener("click", () => {
    void runQuery(editor.value, activePresetId);
  });

  clearButton.addEventListener("click", () => {
    if (running) return;
    editor.value = "";
    activePresetId = null;
    markActivePreset(null);
    syncGutter();
    resetResults();
    setStatus("Editor cleared. Pick a preset or write SQL.");
    void refreshCli();
    void syncSqlUrl("").catch(() => undefined);
    editor.focus();
  });

  shareButton.addEventListener("click", () => {
    void (async () => {
      const url = await buildShareUrl(editor.value);
      const copied = await copyText(url);
      setButtonFeedback(shareButton, copied ? "Link copied" : "Copy failed");
      setStatus(
        copied
          ? "Shareable URL copied. The SQL is compressed into ?sql=."
          : "Could not copy the URL. Use the address bar after running.",
      );
    })();
  });

  copyCliButton.addEventListener("click", () => {
    void (async () => {
      await refreshCli();
      const copied = await copyText(cliOutput.textContent ?? "");
      setButtonFeedback(copyCliButton, copied ? "Copied" : "Copy failed");
      setStatus(
        copied
          ? "CLI command copied. It uses the published Parquet base."
          : "Could not copy the command.",
      );
    })();
  });

  csvButton.addEventListener("click", () => exportResult("csv"));
  jsonButton.addEventListener("click", () => exportResult("json"));

  for (const button of presetButtons) {
    button.addEventListener("click", () => {
      if (running) return;
      const preset = PRESETS.find((candidate) => candidate.id === button.dataset.presetId);
      if (!preset) return;
      editor.value = preset.sql;
      activePresetId = preset.id;
      markActivePreset(preset.id);
      syncGutter();
      void refreshCli();
      void runQuery(preset.sql, preset.id);
    });
  }

  editor.addEventListener("input", () => {
    syncGutter();
    clearActivePresetIfEdited();
    void refreshCli();
    scheduleUrlSync();
  });

  editor.addEventListener("scroll", () => {
    gutter.scrollTop = editor.scrollTop;
  });

  editor.addEventListener("keydown", (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
      event.preventDefault();
      void runQuery(editor.value, activePresetId);
      return;
    }
    if (event.key === "Tab" && !event.shiftKey) {
      event.preventDefault();
      const start = editor.selectionStart;
      const end = editor.selectionEnd;
      editor.setRangeText("  ", start, end, "end");
      syncGutter();
      clearActivePresetIfEdited();
      void refreshCli();
      scheduleUrlSync();
    }
  });

  window.addEventListener("popstate", () => {
    void hydrateFromUrl();
  });

  window.addEventListener("pagehide", (event) => {
    if (event.persisted) return;
    const current = engine;
    engine = null;
    engineBoot = null;
    if (urlTimer !== null) window.clearTimeout(urlTimer);
    if (current) void current.terminate();
  });
}
