import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import type { DivergenceCardData, HsnSlice, SectorSlice } from "@arthagraph/contracts";
import { buildDivergenceCard, buildHsnCard, buildSectorCard } from "../cards.js";
import type { SectorSliceExtras } from "../data.js";
import { generateOgCards, inspectPng } from "../generate-og.js";
import type { OgManifest } from "../types.js";

const HERE = dirname(fileURLToPath(import.meta.url));
const FIXTURE_DIR = resolve(HERE, "../../../contracts/fixtures/api/v1");
const BUDGET = 120 * 1024;
const CARD_COUNT = 16;

function sha256(buffer: Buffer): string {
  return createHash("sha256").update(buffer).digest("hex");
}

function readFixture<T>(relative: string): T {
  return JSON.parse(readFileSync(join(FIXTURE_DIR, relative), "utf8")) as T;
}

function scratch(prefix: string): string {
  return mkdtempSync(join(tmpdir(), `arthagraph-${prefix}-`));
}

test("renders every card as a valid 1200x630 PNG under 120 KB", async () => {
  const outDir = scratch("og-shape");
  try {
    const result = await generateOgCards({
      inputDir: FIXTURE_DIR,
      outDir,
      cachePath: join(outDir, ".og-cache.json"),
      force: true,
    });

    assert.equal(result.rendered, CARD_COUNT);
    assert.equal(result.skipped, 0);
    const manifest = JSON.parse(readFileSync(result.manifestPath, "utf8")) as OgManifest;
    assert.equal(manifest.cards.length, CARD_COUNT);
    assert.equal(
      manifest.total_bytes,
      manifest.cards.reduce((sum, card) => sum + card.bytes, 0),
    );

    const kinds = new Set(manifest.cards.map((card) => card.type));
    for (const kind of ["default", "sector", "entity", "hsn", "divergence"] as const) {
      assert.ok(kinds.has(kind), `missing ${kind} card`);
    }
    assert.equal(manifest.cards[0]?.path, "default.png");

    for (const card of manifest.cards) {
      const png = readFileSync(join(outDir, card.path));
      assert.equal(png.subarray(0, 8).toString("hex"), "89504e470d0a1a0a", card.path);
      const info = inspectPng(png);
      assert.equal(info.width, 1200, `${card.path} width`);
      assert.equal(info.height, 630, `${card.path} height`);
      assert.ok(png.length < BUDGET, `${card.path} is ${png.length} bytes`);
      assert.equal(sha256(png), card.sha256, `${card.path} sha256`);
    }
  } finally {
    rmSync(outDir, { recursive: true, force: true });
  }
});

test("cache hits skip unchanged cards and manifest is stable", async () => {
  const outDir = scratch("og-cache");
  try {
    const first = await generateOgCards({ inputDir: FIXTURE_DIR, outDir });
    const firstManifest = readFileSync(first.manifestPath, "utf8");
    assert.equal(first.rendered, CARD_COUNT);
    assert.equal(first.skipped, 0);

    const second = await generateOgCards({ inputDir: FIXTURE_DIR, outDir });
    const secondManifest = readFileSync(second.manifestPath, "utf8");
    assert.equal(second.rendered, 0);
    assert.equal(second.skipped, CARD_COUNT);
    assert.equal(secondManifest, firstManifest);

    const cache = JSON.parse(readFileSync(join(outDir, ".og-cache.json"), "utf8")) as {
      entries: Record<string, unknown>;
    };
    assert.equal(Object.keys(cache.entries).length, CARD_COUNT);
  } finally {
    rmSync(outDir, { recursive: true, force: true });
  }
});

test("two clean generations are byte-identical", async () => {
  const left = scratch("og-left");
  const right = scratch("og-right");
  try {
    const first = await generateOgCards({ inputDir: FIXTURE_DIR, outDir: left, force: true });
    const second = await generateOgCards({ inputDir: FIXTURE_DIR, outDir: right, force: true });
    assert.equal(
      readFileSync(first.manifestPath, "utf8"),
      readFileSync(second.manifestPath, "utf8"),
    );
    assert.equal(first.cards.length, second.cards.length);
    for (const card of first.cards) {
      assert.deepEqual(
        readFileSync(join(left, card.path)),
        readFileSync(join(right, card.path)),
        card.path,
      );
    }
  } finally {
    rmSync(left, { recursive: true, force: true });
    rmSync(right, { recursive: true, force: true });
  }
});

test("nullable AMFI SIP falls back to market-wide equity net flow", () => {
  const slice = readFixture<SectorSlice>("sectors/chemicals.json") as SectorSliceExtras;
  const withNullSip: SectorSliceExtras = {
    ...slice,
    metrics: { ...slice.metrics, amfi_sip_12m_inr_cr: null },
  };
  const card = buildSectorCard(withNullSip);
  assert.equal(card.stats[0]?.label, "AMFI MKT-WIDE EQ 12M");

  const withSip: SectorSliceExtras = {
    ...slice,
    metrics: { ...slice.metrics, amfi_sip_12m_inr_cr: 5000 },
  };
  assert.equal(buildSectorCard(withSip).stats[0]?.label, "AMFI SIP 12M");
});

test("world partner rows WL and ALL never become the top partner", () => {
  const slice = readFixture<HsnSlice>("hsn/29339991.json");
  const worldRows = [
    {
      partner_iso2: "WL",
      flow_direction: "export" as const,
      value_usd_mn: 999,
      share_pct: 99,
      quantity: null,
      unit_code: "KGM" as const,
      unit_price_usd: null,
    },
    {
      partner_iso2: "ALL",
      flow_direction: "export" as const,
      value_usd_mn: 999,
      share_pct: 99,
      quantity: null,
      unit_code: "KGM" as const,
      unit_price_usd: null,
    },
  ];
  const card = buildHsnCard({ ...slice, partners_12m: [...worldRows, ...slice.partners_12m] });
  const top = card.stats.find((stat) => stat.label === "TOP PARTNER");
  assert.ok(top !== undefined);
  assert.ok(top.value.startsWith("US"), `expected a real partner, got ${top.value}`);
});

test("sector divergence cards label market-wide AMFI equity and never claim absorption", () => {
  const fixture = readFixture<DivergenceCardData>("divergence/pharmaceuticals.json");
  const card = buildDivergenceCard(fixture);
  const labels = card.stats.map((stat) => stat.label);
  assert.ok(labels.includes("AMFI MKT-WIDE EQ"));
  assert.ok(labels.includes("DOMESTIC SCOPE"));
  assert.equal(labels.includes("ABSORPTION"), false);
  assert.match(card.subtitle, /market-wide/i);
  assert.match(card.warning ?? "", /MARKET-WIDE/);
  assert.match(card.chart.series[1]?.label ?? "", /MKT-WIDE/);
});

test("the total-market divergence card shows exact absorption and a dynamic window", () => {
  const fixture = readFixture<DivergenceCardData>("divergence/chemicals.json");
  const market = buildDivergenceCard({
    ...fixture,
    sector_id: "sec:total-market-equity",
    sector_name: "Total Market Equity",
    slug: "total-market-equity",
    headline: "Market-wide equity demand absorbed all FPI equity selling",
    absorption_ratio: 3.5919,
  });
  assert.match(market.typeLabel, /TOTAL MARKET/);
  assert.equal(market.warning, null);
  assert.equal(market.permalink, "/#divergences");
  const absorption = market.stats.find((stat) => stat.label === "ABSORPTION");
  assert.equal(absorption?.value, "3.59×");
  assert.match(market.subtitle, /Market-wide/);

  const wider = buildDivergenceCard({ ...fixture, window_months: 9 });
  assert.match(wider.heroLabel, /9M/);
  assert.match(wider.delta?.text ?? "", /9M/);
  assert.equal(
    wider.stats.some((stat) => stat.label === "ABSORPTION"),
    false,
  );
});
