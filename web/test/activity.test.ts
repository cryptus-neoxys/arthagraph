import assert from "node:assert/strict";
import test from "node:test";
import { type ActivitySlice, activityRows } from "../src/lib/activity.ts";

const slice: ActivitySlice = {
  schema_version: "1.0.0",
  snapshot_date: "2026-09-01",
  observations: [
    {
      month: "2026-04",
      metric_id: "ppac.atf",
      unit: "thousand_metric_tonnes",
      value: 0,
      source_url: "https://example.org/fuel",
    },
    {
      month: "2026-05",
      metric_id: "dgca.domestic_passengers",
      unit: "passengers",
      value: 123,
      source_url: "https://example.org/traffic",
    },
  ],
};

test("months align across publishers without imputing missing values or dropping reported zero", () => {
  const rows = activityRows(slice);
  assert.deepEqual(
    rows.map(([month]) => month),
    ["2026-05", "2026-04"],
  );
  assert.equal(rows[0][1].has("ppac.atf"), false);
  assert.equal(rows[1][1].get("ppac.atf")?.value, 0);
  assert.throws(
    () => activityRows({ ...slice, observations: [...slice.observations, slice.observations[0]] }),
    /Duplicate/,
  );
  assert.throws(
    () =>
      activityRows({ ...slice, observations: [{ ...slice.observations[0], unit: "passengers" }] }),
    /Invalid/,
  );
});
