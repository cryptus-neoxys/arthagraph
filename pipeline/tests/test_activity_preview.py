import json

import pytest
from arthagraph_pipeline.cli import main

ROW = {
    "month": "2026-03",
    "metric_id": "ppac.atf",
    "unit": "thousand_metric_tonnes",
    "value": 0,
    "source_url": "https://ppac.gov.in/consumption/products-wise",
}


def invoke(tmp_path, rows):
    staged = tmp_path / "rows.json"
    staged.write_text(json.dumps(rows))
    return main(
        [
            "preview-activity",
            "--input",
            str(staged),
            "--snapshot",
            "2026-06-30",
            "--out-dir",
            str(tmp_path / "private"),
        ]
    )


def test_cli_keeps_zero_gaps_and_deterministic_bytes(tmp_path):
    may = {**ROW, "month": "2026-05", "value": 15.2}
    assert invoke(tmp_path, [may, ROW]) == 0
    artifact = tmp_path / "private/activity/energy-aviation.json"
    first = artifact.read_bytes()
    assert json.loads(first) == {
        "schema_version": "1.0.0",
        "snapshot_date": "2026-06-30",
        "observations": [ROW, may],
    }
    assert invoke(tmp_path, [ROW, may]) == 0
    assert artifact.read_bytes() == first
    assert invoke(tmp_path, [ROW, ROW]) == 1
    assert artifact.read_bytes() == first


@pytest.mark.parametrize(
    "override",
    [
        {"source_url": "https://ppac.gov.in.example.org/consumption"},
        {"unit": "litres"},
        {"value": True},
        {"value": -1},
        {"month": "2026-07"},
        {
            "metric_id": "dgca.domestic_load_factor",
            "unit": "percent",
            "value": 101,
            "source_url": "https://www.dgca.gov.in/report.pdf",
        },
        {
            "metric_id": "dgca.domestic_passengers",
            "unit": "passengers",
            "value": 2.5,
            "source_url": "https://www.dgca.gov.in/report.pdf",
        },
    ],
)
def test_invalid_observation_does_not_create_a_release(tmp_path, override):
    assert invoke(tmp_path, [{**ROW, **override}]) == 1
    assert not (tmp_path / "private").exists()
