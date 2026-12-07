import uPlot from "uplot";
import "uplot/dist/uPlot.min.css";
import type {
  ChartMetricDefinition,
  ChartPayload,
  ChartSeriesDefinition,
  ChartWindow,
} from "../lib/chart-types";
import { formatCompact, formatMonthCode, formatNumber } from "../lib/format";

const WINDOWS: readonly ChartWindow[] = ["12m", "36m", "all"];

function monthEpoch(month: string): number {
  const [year, monthNumber] = month.split("-").map(Number);
  return Date.UTC(year ?? 1970, (monthNumber ?? 1) - 1, 1) / 1000;
}

function stateFromUrl(payload: ChartPayload): {
  window: ChartWindow;
  metric: ChartMetricDefinition;
} {
  const params = new URLSearchParams(window.location.search);
  const rawWindow = params.get("window");
  const windowKey = WINDOWS.includes(rawWindow as ChartWindow)
    ? (rawWindow as ChartWindow)
    : (payload.defaultWindow ?? "12m");
  const rawMetric = params.get("metric");
  const fallback = payload.metrics[0];
  if (!fallback) throw new Error("Chart payload has no metrics.");
  const metric =
    payload.metrics.find((candidate) => candidate.id === rawMetric) ??
    payload.metrics.find((candidate) => candidate.id === payload.defaultMetric) ??
    fallback;
  return { window: windowKey, metric };
}

function setUrlState(key: "window" | "metric", value: string): void {
  const url = new URL(window.location.href);
  url.searchParams.set(key, value);
  window.history.replaceState(null, "", `${url.pathname}${url.search}${url.hash}`);
}

function resolveColors(): Record<string, string> {
  const styles = getComputedStyle(document.documentElement);
  const read = (token: string, fallback: string): string =>
    styles.getPropertyValue(token).trim() || fallback;
  return {
    accent: read("--color-accent", "#38bdf8"),
    inflow: read("--color-inflow", "#10b981"),
    outflow: read("--color-outflow", "#f43f5e"),
    warn: read("--color-warn", "#f59e0b"),
    muted: read("--color-muted", "#a1a1aa"),
    ink: read("--color-ink", "#f4f4f5"),
    line: read("--color-line", "#27272a"),
    surface: read("--color-surface", "#111114"),
    mono: read("--font-mono", "ui-monospace, monospace"),
  };
}

function filteredRows(payload: ChartPayload, windowKey: ChartWindow) {
  if (windowKey === "all") return [...payload.rows];
  const limit = windowKey === "12m" ? 12 : 36;
  return payload.rows.slice(-limit);
}

function windowLabel(payload: ChartPayload, windowKey: ChartWindow): string {
  const count = filteredRows(payload, windowKey).length;
  if (windowKey === "12m") return `Last ${count} months`;
  if (windowKey === "36m") {
    return count < 36 ? `36m requested · ${count}m available` : `Last ${count} months`;
  }
  return `Full history · ${count} months`;
}

function numeric(value: string | number | null | undefined): number | null {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  return null;
}

function buildSeries(
  definition: ChartSeriesDefinition,
  colors: Record<string, string>,
  count: number,
): uPlot.Series {
  const color = colors[definition.color] ?? colors.accent;
  return {
    label: definition.label,
    stroke: color,
    width: 1.75,
    dash: definition.dashed ? [4, 3] : undefined,
    points: {
      show: count <= 14,
      size: 4,
      width: 1.25,
      stroke: color,
      fill: colors.surface,
    },
    value(_u, value) {
      return value == null ? "—" : formatNumber(Number(value), 2);
    },
  };
}

function drawMarker(
  u: uPlot,
  marker: NonNullable<ChartPayload["marker"]>,
  color: string,
  font: string,
) {
  const x = u.valToPos(monthEpoch(marker.date), "x");
  if (!Number.isFinite(x) || x < 0 || x > u.bbox.width) return;
  const left = u.bbox.left + x;
  const ctx = u.ctx;
  ctx.save();
  ctx.strokeStyle = color;
  ctx.lineWidth = 1;
  ctx.setLineDash([3, 4]);
  ctx.beginPath();
  ctx.moveTo(left, u.bbox.top);
  ctx.lineTo(left, u.bbox.top + u.bbox.height);
  ctx.stroke();
  ctx.setLineDash([]);
  ctx.fillStyle = color;
  ctx.font = font;
  ctx.textAlign = "left";
  ctx.fillText(marker.label, Math.min(left + 5, u.bbox.left + u.bbox.width - 92), u.bbox.top + 11);
  ctx.restore();
}

export function mountTimeSeriesCharts(): void {
  const roots = document.querySelectorAll<HTMLElement>("[data-chart-root]");
  for (const root of roots) {
    if (root.dataset.chartReady === "true") continue;
    const id = root.id;
    const host = root.querySelector<HTMLElement>("[data-chart-host]");
    const dataScript = root.querySelector<HTMLScriptElement>("[data-chart-data]");
    const errorNode = root.querySelector<HTMLElement>("[data-chart-error]");
    const windowNote = root.querySelector<HTMLElement>("[data-window-note]");
    if (!host || !dataScript) continue;
    const chartHost = host;

    let payload: ChartPayload;
    try {
      payload = JSON.parse(dataScript.textContent ?? "{}") as ChartPayload;
    } catch {
      if (errorNode) errorNode.hidden = false;
      continue;
    }

    if (
      !Array.isArray(payload.rows) ||
      !Array.isArray(payload.metrics) ||
      payload.metrics.length === 0
    ) {
      if (errorNode) errorNode.hidden = false;
      continue;
    }

    root.dataset.chartReady = "true";
    const colors = resolveColors();
    const mono = colors.mono.includes(",") ? colors.mono : "ui-monospace, monospace";
    const axisFont = `10px ${mono}`;
    let state = stateFromUrl(payload);
    let chart: uPlot | null = null;

    function syncControls(): void {
      root.querySelectorAll<HTMLButtonElement>("[data-window]").forEach((button) => {
        button.setAttribute("aria-pressed", String(button.dataset.window === state.window));
      });
      root.querySelectorAll<HTMLButtonElement>("[data-metric]").forEach((button) => {
        button.setAttribute("aria-pressed", String(button.dataset.metric === state.metric.id));
      });
      if (windowNote) windowNote.textContent = windowLabel(payload, state.window);
      const unit = root.querySelector<HTMLElement>("[data-chart-unit]");
      if (unit) unit.textContent = state.metric.unit;
      const live = root.querySelector<HTMLElement>("[data-chart-live]");
      if (live) {
        live.textContent = `${state.metric.label}, ${windowLabel(payload, state.window)}.`;
      }
    }

    function render(): void {
      if (chart) {
        chart.destroy();
        chart = null;
      }

      const rows = filteredRows(payload, state.window);
      const x = rows.map((row) => monthEpoch(row.month));
      const data: uPlot.AlignedData = [
        x,
        ...state.metric.series.map((series) => rows.map((row) => numeric(row[series.key]))),
      ];

      const width = Math.max(280, chartHost.clientWidth || root.clientWidth || 640);
      const height = Number(root.dataset.height ?? "260");
      const marker = payload.marker;
      const tickStep =
        width < 520
          ? rows.length > 8
            ? 3
            : rows.length > 6
              ? 2
              : 1
          : rows.length > 18
            ? 3
            : rows.length > 12
              ? 2
              : 1;
      const xSplits = rows
        .filter((_, index) => index % tickStep === 0 || index === rows.length - 1)
        .map((row) => monthEpoch(row.month));

      const options: uPlot.Options = {
        width,
        height,
        pxAlign: 0,
        padding: [10, 24, 0, 0],
        cursor: {
          drag: { x: true, y: false, setScale: false },
          points: { size: 5 },
        },
        legend: { show: true, live: true },
        scales: {
          x: { time: true },
          y: state.metric.zeroBaseline
            ? {
                range: (_u, min, max) => {
                  const low = Math.min(0, min ?? 0);
                  const high = Math.max(0, max ?? 0);
                  const pad = (high - low) * 0.08 || 1;
                  return [low < 0 ? low - pad : 0, high > 0 ? high + pad : 0];
                },
              }
            : { auto: true },
        },
        axes: [
          {
            stroke: colors.muted,
            font: axisFont,
            size: 34,
            gap: 8,
            grid: { stroke: colors.line, width: 1 },
            ticks: { stroke: colors.line, width: 1 },
            splits: () => xSplits,
            space: 56,
            values: (_u, splits) =>
              splits.map((value) => formatMonthCode(new Date(value * 1000).toISOString())),
          },
          {
            stroke: colors.muted,
            font: axisFont,
            size: 52,
            gap: 8,
            grid: { stroke: colors.line, width: 1 },
            ticks: { stroke: colors.line, width: 1 },
            values: (_u, splits) => splits.map((value) => formatCompact(value)),
          },
        ],
        series: [
          {
            label: "Month",
            value(_u, value) {
              return value == null
                ? "—"
                : formatMonthCode(new Date(Number(value) * 1000).toISOString());
            },
          },
          ...state.metric.series.map((series) => buildSeries(series, colors, rows.length)),
        ],
        hooks: {
          draw: marker
            ? [
                (u) => {
                  drawMarker(u, marker, colors.warn, `10px ${mono}`);
                },
              ]
            : [],
        },
      };

      try {
        chart = new uPlot(options, data, chartHost);
        if (errorNode) errorNode.hidden = true;
      } catch {
        if (errorNode) errorNode.hidden = false;
      }
    }

    root.querySelectorAll<HTMLButtonElement>("[data-window]").forEach((button) => {
      button.addEventListener("click", () => {
        const next = button.dataset.window as ChartWindow | undefined;
        if (!next || !WINDOWS.includes(next)) return;
        state = { ...state, window: next };
        setUrlState("window", next);
        syncControls();
        render();
        window.dispatchEvent(
          new CustomEvent("arthagraph:chart-state", { detail: { source: id, key: "window" } }),
        );
      });
    });

    root.querySelectorAll<HTMLButtonElement>("[data-metric]").forEach((button) => {
      button.addEventListener("click", () => {
        const next = payload.metrics.find((metric) => metric.id === button.dataset.metric);
        if (!next) return;
        state = { ...state, metric: next };
        setUrlState("metric", next.id);
        syncControls();
        render();
      });
    });

    window.addEventListener("arthagraph:chart-state", (event) => {
      const detail = (event as CustomEvent<{ source?: string; key?: string }>).detail;
      if (detail?.source === id || detail?.key !== "window") return;
      state = stateFromUrl(payload);
      syncControls();
      render();
    });

    const observer = new ResizeObserver(() => {
      if (!chart) return;
      const width = Math.max(280, chartHost.clientWidth || 0);
      chart.setSize({ width, height: Number(root.dataset.height ?? "260") });
    });
    observer.observe(chartHost);

    if (document.fonts?.ready) {
      void document.fonts.ready.then(() => {
        if (chart && chartHost.clientWidth > 0) {
          chart.setSize({
            width: Math.max(280, chartHost.clientWidth),
            height: Number(root.dataset.height ?? "260"),
          });
        }
      });
    }

    syncControls();
    render();
  }
}
