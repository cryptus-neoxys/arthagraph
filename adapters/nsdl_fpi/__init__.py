"""NSDL fortnightly/sectoral FPI flow adapter (Wave 1: wt/adapter-nsdl).

Exports are lazy so ``python -m adapters.nsdl_fpi.fetch`` does not import the
module it is about to execute.
"""

from __future__ import annotations

import importlib

_LAZY_EXPORTS = {
    "ADAPTER_VERSION": "constants",
    "CADENCE": "constants",
    "LICENSE_ID": "constants",
    "LICENSE_TAG": "constants",
    "PARSER_VERSION": "constants",
    "SELECTION_URL": "constants",
    "SOURCE_ID": "constants",
    "FetchError": "fetch",
    "NsdlFpiAdapter": "fetch",
    "PeriodNotPublishedError": "fetch",
    "PoliteRateLimiter": "fetch",
    "ReportLink": "fetch",
    "parse_selection_page": "fetch",
    "probe": "fetch",
    "MissingGrandTotalError": "parse",
    "ParseError": "parse",
    "RECONCILIATION_TOLERANCE": "parse",
    "ReportLayoutError": "parse",
    "UnmappedSectorError": "parse",
    "parse": "parse",
    "parse_report": "parse",
    "parse_report_html": "parse",
    "reconciliation_errors": "parse",
    "SectorRegistry": "sectors",
    "SectorRegistryError": "sectors",
    "default_sector_registry_path": "sectors",
    "load_sector_registry": "sectors",
}

__all__ = sorted(_LAZY_EXPORTS)


def __getattr__(name: str) -> object:
    module_name = _LAZY_EXPORTS.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module = importlib.import_module(f".{module_name}", __name__)
    value = getattr(module, name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})
