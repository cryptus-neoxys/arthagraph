export type ChartColor = "accent" | "inflow" | "outflow" | "warn" | "muted" | "ink";
export type ChartWindow = "12m" | "36m" | "all";

export interface ChartSeriesDefinition {
  key: string;
  label: string;
  color: ChartColor;
  dashed?: boolean;
}

export interface ChartMetricDefinition {
  id: string;
  label: string;
  unit: string;
  series: readonly ChartSeriesDefinition[];
  zeroBaseline?: boolean;
}

export interface ChartRow {
  month: string;
  [key: string]: string | number | null;
}

export interface ChartMarker {
  date: string;
  label: string;
}

export interface ChartPayload {
  rows: readonly ChartRow[];
  metrics: readonly ChartMetricDefinition[];
  defaultMetric: string;
  defaultWindow?: ChartWindow;
  marker?: ChartMarker | null;
}

export interface ChartTableColumn {
  label: string;
  numeric?: boolean;
}

export interface ChartTableRow {
  cells: readonly string[];
  month?: string;
}

export interface ChartTableDefinition {
  caption: string;
  columns: readonly ChartTableColumn[];
  rows: readonly ChartTableRow[];
}
