import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { join } from "node:path";
import test from "node:test";

import { callTool, fixtureApiRoot, readEnvelope, readError, startServer } from "./helpers.js";

interface DivergenceData {
  total: number;
  count: number;
  has_more: boolean;
  items: Array<{
    slug: string;
    sector_id: string;
    source_url: string;
    headline: string;
    absorption_ratio: number | null;
    subhead: string;
  }>;
}

test("search returns ranked sectors and paginates within bounds", async () => {
  const harness = await startServer();
  try {
    const first = await callTool(harness.client, "search_indian_economy", {
      query: "chemicals",
      limit: 2,
    });
    const firstEnvelope = readEnvelope(first);
    const firstData = firstEnvelope.data as {
      total: number;
      count: number;
      results: Array<{ id: string; kind: string; label: string }>;
    };
    assert.equal(firstData.results[0]?.id, "sector:chemicals");
    assert.equal(firstData.results[0]?.kind, "sector");
    assert.equal(firstData.count, 2);
    assert.equal(firstData.total, 2);
    assert.deepEqual(firstEnvelope.license, [
      "GODL-India",
      "Upstream-Attributed-NonCommercial-Research",
    ]);

    const second = await callTool(harness.client, "search_indian_economy", {
      query: "hsn",
      limit: 2,
      offset: 2,
    });
    const secondData = readEnvelope(second).data as {
      total: number;
      results: Array<{ id: string }>;
    };
    assert.equal(secondData.total, 6);
    assert.equal(secondData.results.length, 2);
    assert.notEqual(secondData.results[0]?.id, firstData.results[0]?.id);
  } finally {
    await harness.client.close();
    await harness.server.close();
  }
});

test("search filters by kind and returns an empty page for no matches", async () => {
  const harness = await startServer();
  try {
    const entitySearch = await callTool(harness.client, "search_indian_economy", {
      query: "sun pharma",
      kind: "entity",
    });
    const hits = (readEnvelope(entitySearch).data as { results: Array<{ kind: string }> }).results;
    assert.ok(hits.length > 0);
    assert.ok(hits.every((hit) => hit.kind === "entity"));

    const empty = await callTool(harness.client, "search_indian_economy", {
      query: "zzzz-not-a-sector",
    });
    const emptyData = readEnvelope(empty).data as {
      total: number;
      count: number;
      results: unknown[];
    };
    assert.equal(emptyData.total, 0);
    assert.equal(emptyData.count, 0);
    assert.deepEqual(emptyData.results, []);
  } finally {
    await harness.client.close();
    await harness.server.close();
  }
});

test("sector flows honor the trailing-month bound and carry both licenses", async () => {
  const harness = await startServer();
  try {
    const result = await callTool(harness.client, "get_sector_flows", {
      sector_slug: "chemicals",
      months: 6,
    });
    const envelope = readEnvelope(result);
    const data = envelope.data as {
      sector_id: string;
      canonical_name: string;
      months_returned: number;
      timeseries: Array<{ month: string }>;
      metrics: { entity_count: number };
      divergence: { headline: string; absorption_ratio: number | null; subhead: string } | null;
      notes: string[];
    };
    assert.equal(data.sector_id, "sec:chemicals");
    assert.equal(data.canonical_name, "Chemicals");
    assert.equal(data.months_returned, 6);
    assert.equal(data.timeseries.length, 6);
    assert.equal(data.metrics.entity_count, 3);
    assert.match(data.divergence?.headline ?? "", /market-wide/i);
    assert.equal(data.divergence?.absorption_ratio, null);
    assert.match(data.divergence?.subhead ?? "", /not sector-specific/);
    assert.ok(data.notes.some((note) => /market-wide, not sector-specific/.test(note)));
    assert.deepEqual(envelope.license, [
      "Upstream-Attributed-NonCommercial-Research",
      "GODL-India",
    ]);
    assert.match(envelope.source_url, /\/sectors\/chemicals\.json$/);
  } finally {
    await harness.client.close();
    await harness.server.close();
  }
});

test("entity telemetry resolves ISINs, symbols, and names", async () => {
  const harness = await startServer();
  try {
    const byIsin = await callTool(harness.client, "get_entity_telemetry", {
      isin_or_symbol: "INE044A01036",
      months: 6,
    });
    const isinEnvelope = readEnvelope(byIsin);
    const isinData = isinEnvelope.data as {
      display_name: string;
      resolution: { matched_by: string };
      trade_timeseries: Array<{ month: string }>;
    };
    assert.equal(isinData.display_name, "Sun Pharma");
    assert.equal(isinData.resolution.matched_by, "isin");
    assert.equal(isinData.trade_timeseries.length, 12);
    assert.equal(isinEnvelope.license[0], "GODL-India");

    const bySymbol = await callTool(harness.client, "get_entity_telemetry", {
      isin_or_symbol: "SUNPHARMA",
    });
    const symbolData = readEnvelope(bySymbol).data as {
      display_name: string;
      resolution: { matched_by: string; isin: string };
    };
    assert.equal(symbolData.display_name, "Sun Pharma");
    assert.equal(symbolData.resolution.matched_by, "search");
    assert.equal(symbolData.resolution.isin, "INE044A01036");
  } finally {
    await harness.client.close();
    await harness.server.close();
  }
});

test("entity telemetry returns NOT_FOUND for an unknown company", async () => {
  const harness = await startServer();
  try {
    const result = await callTool(harness.client, "get_entity_telemetry", {
      isin_or_symbol: "Nonexistent Widgets",
    });
    const error = readError(result);
    assert.equal(error.code, "NOT_FOUND");
    assert.match(String(error.details?.hint), /search_indian_economy/);
  } finally {
    await harness.client.close();
    await harness.server.close();
  }
});

test("HSN tool defaults to the WL world aggregate computed from partner rows", async () => {
  const harness = await startServer();
  try {
    const fixture = JSON.parse(
      await readFile(join(fixtureApiRoot(), "hsn", "29339990.json"), "utf8"),
    ) as {
      partners_12m: Array<{
        partner_iso2: string;
        flow_direction: string;
        value_usd_mn: number;
      }>;
    };
    const result = await callTool(harness.client, "get_trade_hsn", { hsn_code: "29339990" });
    const data = readEnvelope(result).data as {
      partner_iso2: string;
      world_aggregate: boolean;
      flows: Record<string, { value_usd_mn: number; partner_count: number; share_pct: number }>;
      available_partners: string[];
    };
    assert.equal(data.partner_iso2, "WL");
    assert.equal(data.world_aggregate, true);
    assert.equal(data.flows.export?.partner_count, 7);
    assert.equal(data.flows.export?.share_pct, 100);
    assert.ok(
      Math.abs(
        (data.flows.export?.value_usd_mn ?? 0) -
          fixture.partners_12m
            .filter((row) => row.flow_direction === "export")
            .reduce((sum, row) => sum + row.value_usd_mn, 0),
      ) < 0.000_001,
    );
    assert.deepEqual(data.available_partners, ["AE", "CN", "DE", "JP", "KR", "SG", "US"]);
  } finally {
    await harness.client.close();
    await harness.server.close();
  }
});

test("HSN tool isolates a partner and pads short codes", async () => {
  const harness = await startServer();
  try {
    const result = await callTool(harness.client, "get_trade_hsn", {
      hsn_code: "2916-3990",
      partner_iso2: "CN",
    });
    const data = readEnvelope(result).data as {
      hsn_code: string;
      partner_iso2: string;
      world_aggregate: boolean;
      flows: Record<string, { share_pct: number }>;
      partners: unknown[];
    };
    assert.equal(data.hsn_code, "29163990");
    assert.equal(data.partner_iso2, "CN");
    assert.equal(data.world_aggregate, false);
    assert.equal(data.partners.length, 2);
    assert.ok((data.flows.import?.share_pct ?? 0) > 0);

    const missing = await callTool(harness.client, "get_trade_hsn", { hsn_code: "541" });
    const error = readError(missing);
    assert.equal(error.code, "NOT_FOUND");
    assert.equal(error.details?.hsn_code, "00000541");
  } finally {
    await harness.client.close();
    await harness.server.close();
  }
});

test("HSN tool reports published partners when a country is absent", async () => {
  const harness = await startServer();
  try {
    const result = await callTool(harness.client, "get_trade_hsn", {
      hsn_code: "29339990",
      partner_iso2: "ZZ",
    });
    const error = readError(result);
    assert.equal(error.code, "NOT_FOUND");
    assert.deepEqual(error.details?.available_partners, ["AE", "CN", "DE", "JP", "KR", "SG", "US"]);
  } finally {
    await harness.client.close();
    await harness.server.close();
  }
});

test("latest divergences are ordered, bounded, and carry source URLs", async () => {
  const harness = await startServer();
  try {
    const all = await callTool(harness.client, "get_latest_divergences", {});
    const allData = readEnvelope(all).data as unknown as DivergenceData;
    assert.equal(allData.total, 2);
    assert.equal(allData.count, 2);
    assert.equal(allData.has_more, false);
    for (const item of allData.items) {
      assert.match(item.source_url, /\/divergence\/[a-z-]+\.json$/);
      assert.ok(item.headline.length > 0);
      if (item.sector_id === "sec:total-market-equity") {
        assert.ok(item.absorption_ratio !== null);
      } else {
        assert.equal(item.absorption_ratio, null);
        assert.match(item.headline, /market-wide/i);
        assert.match(item.subhead, /not sector-specific/);
      }
    }

    const bounded = await callTool(harness.client, "get_latest_divergences", { limit: 1 });
    const boundedData = readEnvelope(bounded).data as unknown as DivergenceData;
    assert.equal(boundedData.count, 1);
    assert.equal(boundedData.has_more, true);
  } finally {
    await harness.client.close();
    await harness.server.close();
  }
});
