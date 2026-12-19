import calendar
import json

import pytest

from adapters.ppac_fuel import parse_ppac


def report():
    months = {name.lower(): "" for name in calendar.month_name if name}
    return {
        str(i): {**months, "title": name, "april": 10 + i, "january": 0, "total": 999}
        for i, name in enumerate(("LPG", "MS", "ATF", "HSD", "Naphtha"))
    }


def parse(rows):
    return parse_ppac(json.dumps({"result": rows}).encode(), fiscal_start_year=2025)


def test_partial_report_fiscal_rollover_and_units():
    obs = parse(report())
    assert len(obs) == 8
    assert {r.month for r in obs} == {"2025-04", "2026-01"}
    assert {r.unit for r in obs} == {"thousand_metric_tonnes"}
    assert {r.metric_id: r.value for r in obs if r.month == "2025-04"} == {
        "ppac.lpg": 10,
        "ppac.petrol": 11,
        "ppac.atf": 12,
        "ppac.diesel": 13,
    }
    assert all(r.value == 0 for r in obs if r.month == "2026-01")


def test_ambiguous_or_changed_tables_fail_closed():
    rows = report()
    rows["0"]["title"] = "renamed LPG"
    with pytest.raises(ValueError, match="missing products"):
        parse(rows)
    rows["0"]["title"] = "MS"
    with pytest.raises(ValueError, match="duplicate product"):
        parse(rows)
    rows = report()
    rows["0"]["april"] = "12 million"
    with pytest.raises(ValueError, match="invalid april"):
        parse(rows)
