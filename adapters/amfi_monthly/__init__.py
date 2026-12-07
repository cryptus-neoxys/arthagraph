"""AMFI monthly scheme/sector flow adapter (Wave 1: wt/adapter-amfi)."""

from __future__ import annotations

from importlib import import_module
from typing import Any

__all__ = [
    "ADAPTER_VERSION",
    "AMFI_INDEX_URL",
    "CADENCE",
    "LICENSE_ID",
    "POLITE_DELAY_SECONDS",
    "SOURCE_ID",
    "USER_AGENT",
    "AmfiFetchError",
    "AmfiMonthlyAdapter",
    "AmfiParseError",
    "WorkbookLink",
    "discover_workbooks",
    "download_workbook",
    "parse_workbook",
    "probe",
]

_LAZY_EXPORTS = {
    "ADAPTER_VERSION": ("constants", "ADAPTER_VERSION"),
    "AMFI_INDEX_URL": ("constants", "AMFI_INDEX_URL"),
    "CADENCE": ("constants", "CADENCE"),
    "LICENSE_ID": ("constants", "LICENSE_ID"),
    "POLITE_DELAY_SECONDS": ("constants", "POLITE_DELAY_SECONDS"),
    "SOURCE_ID": ("constants", "SOURCE_ID"),
    "USER_AGENT": ("constants", "USER_AGENT"),
    "AmfiFetchError": ("fetch", "AmfiFetchError"),
    "AmfiMonthlyAdapter": ("adapter", "AmfiMonthlyAdapter"),
    "AmfiParseError": ("parse", "AmfiParseError"),
    "WorkbookLink": ("fetch", "WorkbookLink"),
    "discover_workbooks": ("fetch", "discover_workbooks"),
    "download_workbook": ("fetch", "download_workbook"),
    "parse_workbook": ("parse", "parse_workbook"),
    "probe": ("fetch", "probe"),
}


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attribute = target
    module = import_module(f".{module_name}", __name__)
    value = getattr(module, attribute)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(__all__)
