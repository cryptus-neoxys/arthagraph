export const activityMetrics = {
  "ppac.lpg": ["LPG", "thousand_metric_tonnes"],
  "ppac.petrol": ["Petrol", "thousand_metric_tonnes"],
  "ppac.atf": ["Aviation turbine fuel", "thousand_metric_tonnes"],
  "ppac.diesel": ["Diesel", "thousand_metric_tonnes"],
  "dgca.domestic_passengers": ["Domestic passengers", "passengers"],
  "dgca.domestic_load_factor": ["Passenger load factor", "percent"],
} as const;

export type ActivityMetric = keyof typeof activityMetrics;
interface Observation {
  month: string;
  metric_id: ActivityMetric;
  unit: string;
  value: number;
  source_url: string;
}
export interface ActivitySlice {
  schema_version: string;
  snapshot_date: string;
  observations: Observation[];
}

// Join on calendar month, not row position: each source can have different gaps.
export function activityRows(slice: ActivitySlice) {
  if (slice.schema_version !== "1.0.0") throw new Error("Unsupported activity schema");
  const months = new Map<string, Map<ActivityMetric, Observation>>();
  for (const row of slice.observations) {
    if (
      !/^\d{4}-(0[1-9]|1[0-2])$/.test(row.month) ||
      !Object.hasOwn(activityMetrics, row.metric_id) ||
      row.unit !== activityMetrics[row.metric_id][1] ||
      !Number.isFinite(row.value) ||
      !/^https?:\/\//i.test(row.source_url)
    )
      throw new Error("Invalid activity observation");
    const cells = months.get(row.month) ?? new Map<ActivityMetric, Observation>();
    if (cells.has(row.metric_id)) throw new Error("Duplicate activity month and metric");
    cells.set(row.metric_id, row);
    months.set(row.month, cells);
  }
  return [...months.entries()].sort(([a], [b]) => b.localeCompare(a));
}
