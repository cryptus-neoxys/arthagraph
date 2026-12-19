import pytest

from adapters.dgca_aviation import parse_monthly_csv

HEADER = "period_month,scope,basis,measure,value,unit\n"
ROW = "2026-03,scheduled_domestic_total,month,passengers_carried,144.16,lakh passengers"


def parse(rows):
    return parse_monthly_csv((HEADER + rows).encode(), period_month="2026-03")


def test_reported_monthly_count_and_no_invented_load_factor():
    (row,) = parse(ROW)
    assert (row.metric_id, row.value, row.unit) == (
        "dgca.domestic_passengers",
        14416000,
        "passengers",
    )


@pytest.mark.parametrize(
    "bad",
    [
        ROW.replace("month,", "year_to_date,"),
        ROW.replace("scheduled_domestic_total", "Indigo"),
        ROW.replace("2026-03", "2025-03"),
        ROW.replace("144.16", "0.000001"),
        ROW.replace("144.16", "NaN"),
        ROW + "\n" + ROW,
        ROW.replace(
            "passengers_carried,144.16,lakh passengers", "passenger_load_factor,101,percent"
        ),
    ],
)
def test_refuse_ambiguous_or_invalid_observations(bad):
    with pytest.raises(ValueError):
        parse(bad)
