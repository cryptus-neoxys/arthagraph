from datetime import UTC, date, datetime
from types import SimpleNamespace

import duckdb
import pytest
from arthagraph_pipeline.export import SliceBuilder

HSN = "29163990"
MAY = date(2026, 5, 1)
JUNE = date(2026, 6, 1)


@pytest.fixture
def build_slice():
    def compile_rows(rows):
        with duckdb.connect() as db:
            db.execute("""
                CREATE TABLE raw_trade (
                    period_month DATE, hsn_code VARCHAR, hs_taxonomy VARCHAR,
                    unit_code VARCHAR, flow_direction VARCHAR, partner_iso2 VARCHAR,
                    value_usd_mn DOUBLE, quantity DOUBLE, _provenance_id VARCHAR
                )
            """)
            db.executemany(
                "INSERT INTO raw_trade VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        month,
                        HSN,
                        "itc_hs_2026",
                        "KGM",
                        flow,
                        partner,
                        value,
                        quantity,
                        "prov:tradestat_meidb:2026-06",
                    )
                    for month, flow, partner, value, quantity in rows
                ],
            )
            builder = SliceBuilder.__new__(SliceBuilder)
            builder.connection = db
            builder.registry = SimpleNamespace(entities={}, mappings=(), concordance=())
            builder.generated_at = datetime(2026, 6, 30, tzinfo=UTC)
            builder.trade_rows = builder._rows("raw_trade")
            builder.last_12 = [MAY, JUNE]
            monthly = builder._monthly_trade()
            builder.hsn_months = {HSN: [monthly[key] for key in sorted(monthly)]}
            return builder.hsn_slice(HSN)

    return compile_rows


@pytest.mark.parametrize("unreported", [None, 0.0])
def test_partial_coverage_does_not_publish_monthly_or_partner_prices(build_slice, unreported):
    result = build_slice(
        [
            (MAY, "import", "CN", 1.0, 100.0),
            (JUNE, "import", "CN", 3.0, unreported),
            (JUNE, "import", "JP", 1.0, 100.0),
            (JUNE, "export", "CN", 2.0, 200.0),
        ]
    )
    may, june = result.timeseries
    assert may.import_unit_price_usd == 10_000
    assert june.import_value_usd_mn == 4
    assert june.import_quantity is None
    assert june.import_unit_price_usd is None
    assert june.export_unit_price_usd == 10_000

    partners = {(row.partner_iso2, row.flow_direction.value): row for row in result.partners_12m}
    china = partners["CN", "import"]
    assert china.value_usd_mn == 4
    assert china.share_pct == 80
    assert china.quantity is None
    assert china.unit_price_usd is None
    assert partners["JP", "import"].unit_price_usd == 10_000


def test_partial_world_totals_do_not_publish_partner_fallback_price(build_slice):
    result = build_slice(
        [
            (MAY, "import", "WL", 1.0, 100.0),
            (JUNE, "import", "ALL", 3.0, None),
        ]
    )
    (world,) = result.partners_12m
    assert world.partner_iso2 == "WL"
    assert world.value_usd_mn == 4
    assert world.quantity is None
    assert world.unit_price_usd is None


def test_zero_value_unreported_quantity_does_not_poison_price(build_slice):
    result = build_slice(
        [
            (MAY, "import", "CN", 1.0, 100.0),
            (JUNE, "import", "CN", 0.0, None),
            (JUNE, "import", "JP", 3.0, 150.0),
        ]
    )
    assert result.timeseries[-1].import_quantity == 150.0
    assert result.timeseries[-1].import_unit_price_usd == 20_000
    china = next(row for row in result.partners_12m if row.partner_iso2 == "CN")
    assert china.quantity == 100
    assert china.unit_price_usd == 10_000
