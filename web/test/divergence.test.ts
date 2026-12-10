import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import type { DivergenceCardData } from "@arthagraph/contracts";
import {
  displaySectorNote,
  divergenceAbsorption,
  divergenceDomesticLabel,
  divergenceFpiLabel,
  divergenceHeadline,
  divergenceSubhead,
  divergenceWindowChip,
  divergenceWindowLabel,
  isMarketEquityCard,
  MARKET_WIDE_EQUITY_LABEL,
  sortDivergences,
} from "../src/lib/divergence.ts";

const webRoot = path.resolve(fileURLToPath(new URL("..", import.meta.url)));
const repoRoot = path.resolve(webRoot, "..");
const fixtureDir = path.join(repoRoot, "contracts", "fixtures", "api", "v1", "divergence");

function readFixture(name: string): DivergenceCardData {
  return JSON.parse(readFileSync(path.join(fixtureDir, name), "utf8")) as DivergenceCardData;
}

const sectorCard = readFixture("chemicals.json");
const marketCard: DivergenceCardData = {
  ...sectorCard,
  sector_id: "sec:total-market-equity",
  sector_name: "Total Market Equity",
  slug: "total-market-equity",
  headline: "Market-wide equity demand absorbed all FPI equity selling",
  window_months: 9,
  absorption_ratio: 3.5919,
};

const copySources = [
  "components/DivergenceCard.astro",
  "pages/index.astro",
  "pages/sector/[slug].astro",
  "pages/embed/[type]/[id].astro",
  "pages/datasets.astro",
];

test("sector divergence copy labels AMFI as market-wide and never claims absorption", () => {
  assert.equal(MARKET_WIDE_EQUITY_LABEL, "AMFI Mkt-Wide Equity");
  assert.equal(sectorCard.absorption_ratio, null);
  assert.equal(divergenceDomesticLabel(sectorCard), "AMFI Mkt-Wide Equity");
  assert.equal(divergenceFpiLabel(sectorCard), "Sector NSDL FPI equity net");
  assert.equal(divergenceAbsorption(sectorCard), null);
  assert.match(divergenceHeadline(sectorCard), /market-wide/i);
  assert.match(divergenceSubhead(sectorCard), /6-month/);
  assert.match(divergenceSubhead(sectorCard), /not sector-specific/);
  assert.doesNotMatch(divergenceSubhead(sectorCard), /Six-month/i);
  assert.equal(divergenceWindowChip(6), "6M");
  assert.equal(divergenceWindowLabel(6), "6-month");
});

test("the total-market card keeps the exact absorption ratio and a dynamic window", () => {
  assert.ok(isMarketEquityCard(marketCard));
  assert.equal(divergenceDomesticLabel(marketCard), "AMFI domestic equity net");
  assert.equal(divergenceAbsorption(marketCard), 3.5919);
  assert.match(divergenceSubhead({ ...marketCard, window_months: 12 }), /^12-month/);
  assert.match(divergenceHeadline(marketCard), /market-wide/i);
  assert.equal(divergenceWindowChip(marketCard.window_months), "9M");
});

test("legacy sector notes cannot imply sector-level AMFI", () => {
  assert.equal(
    displaySectorNote(
      "FPI flows use NSDL month-end sector snapshots; domestic flows use AMFI monthly aggregates.",
    ),
    "AMFI domestic equity is market-wide, not sector-specific.",
  );
  assert.equal(
    displaySectorNote("Trade values aggregate world rows."),
    "Trade values aggregate world rows.",
  );
});

test("the market card leads the bento and copy no longer hardcodes six months", () => {
  const sorted = sortDivergences([sectorCard, marketCard]);
  assert.equal(sorted[0]?.slug, "total-market-equity");
  assert.equal(sorted[1]?.slug, "chemicals");

  for (const relative of copySources) {
    const source = readFileSync(path.join(webRoot, "src", relative), "utf8");
    assert.doesNotMatch(source, /six[- ]month/i, relative);
  }

  const index = readFileSync(path.join(webRoot, "src", "pages", "index.astro"), "utf8");
  assert.match(index, /reconciliation checks pass/);
  assert.doesNotMatch(index, /trade checks pass/);
  assert.match(index, /divergenceWindowLabel/);

  const component = readFileSync(
    path.join(webRoot, "src", "components", "DivergenceCard.astro"),
    "utf8",
  );
  assert.match(component, /divergenceAbsorption\(card\)/);
  assert.match(component, /divergenceDomesticLabel\(card\)/);
  assert.doesNotMatch(component, /card\.absorption_ratio/);
  assert.match(component, /AMFI mkt-wide equity/);
});
