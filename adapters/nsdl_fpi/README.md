# NSDL fortnightly FPI adapter

Ingests the NSDL fortnightly sector-wise FPI investment report. The adapter is read-only, polite to the portal, and deterministic.

## Use

```bash
# Latest published report
uv run python -m adapters.nsdl_fpi.fetch --out-dir raw_cache/nsdl_fpi

# One specific period end
uv run python -m adapters.nsdl_fpi.fetch --period 2026-11-30 --out-dir raw_cache/nsdl_fpi

# Single-request reachability check
uv run python -m adapters.nsdl_fpi.fetch --probe
```

`--probe` prints:

```json
{
  "geo_blocked_suspected": false,
  "latest_period": "2026-11-30",
  "reachable": true,
  "status_code": 200
}
```

A download writes the upstream HTML and a `.meta.json` sidecar next to it. The sidecar carries `raw_payload_sha256`, source URL, period end, retrieval time, HTTP validators, upstream date, and the license tag.

## Parse

```python
from pathlib import Path

from adapters.nsdl_fpi import NsdlFpiAdapter

adapter = NsdlFpiAdapter(sector_registry_path=Path("registry/sectors.yaml"))
result = adapter.parse(
    Path("raw_cache/nsdl_fpi/FIIInvestSector_Nov302026.html"),
    "prov:nsdl_fpi_sectoral:2026-11-30",
)
```

Facts carry equity, aggregate debt, and hybrid observations. The Grand Total row is published separately in `published_grand_totals`, never as a fact. Unmapped NSDL sector labels raise `UnmappedSectorError`; the adapter does not drop or guess them.

## Test

```bash
uv run pytest adapters/nsdl_fpi
uv run ruff check adapters/nsdl_fpi
uv run ty check
```

Tests are offline and use committed HTML fixtures.
