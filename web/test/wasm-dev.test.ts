import assert from "node:assert/strict";
import test from "node:test";

import { parseRange } from "../src/components/explore/vite-duckdb-wasm-dev.mjs";

test("parses explicit, open-ended, and suffix byte ranges", () => {
  assert.deepEqual(parseRange("bytes=0-15", 100), { start: 0, end: 15 });
  assert.deepEqual(parseRange("bytes=0-0", 100), { start: 0, end: 0 });
  assert.deepEqual(parseRange("bytes=90-", 100), { start: 90, end: 99 });
  assert.deepEqual(parseRange("bytes=-10", 100), { start: 90, end: 99 });
  assert.deepEqual(parseRange("bytes=999-", 40_621_595), {
    start: 999,
    end: 40_621_594,
  });
});

test("clamps an oversized end to the last byte", () => {
  assert.deepEqual(parseRange("bytes=90-200", 100), { start: 90, end: 99 });
  assert.deepEqual(parseRange("bytes=-500", 100), { start: 0, end: 99 });
});

test("rejects malformed or unsatisfiable byte ranges", () => {
  assert.equal(parseRange(undefined, 100), null);
  assert.equal(parseRange("", 100), null);
  assert.equal(parseRange("bytes=", 100), null);
  assert.equal(parseRange("bytes=20-10", 100), null);
  assert.equal(parseRange("bytes=100-", 100), null);
  assert.equal(parseRange("bytes=-0", 100), null);
  assert.equal(parseRange("items=0-1", 100), null);
  assert.equal(parseRange("bytes=0-1,5-6", 100), null);
});
