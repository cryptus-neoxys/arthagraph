import assert from "node:assert/strict";
import test from "node:test";
import { weightedImportUnitPrice } from "../src/lib/trade-price.ts";

const china = { valueUsdMn: 1, quantity: 100, unitCode: "KGM" };
const japan = { valueUsdMn: 3, quantity: 150, unitCode: "KGM" };

test("all-source price weights reported trade by its full quantity", () => {
  assert.equal(weightedImportUnitPrice([china, japan], "KGM"), 16_000);
  assert.equal(
    weightedImportUnitPrice([china, { ...japan, valueUsdMn: 0, quantity: null }], "KGM"),
    10_000,
  );
});

test("missing or zero quantity on a nonzero value suppresses all-source price", () => {
  assert.equal(weightedImportUnitPrice([china, { ...japan, quantity: null }], "KGM"), null);
  assert.equal(weightedImportUnitPrice([china, { ...japan, quantity: 0 }], "KGM"), null);
});

test("mismatched units never create a price comparison", () => {
  assert.equal(weightedImportUnitPrice([china, { ...japan, unitCode: "NOS" }], "KGM"), null);
  assert.equal(weightedImportUnitPrice([], "KGM"), null);
});
