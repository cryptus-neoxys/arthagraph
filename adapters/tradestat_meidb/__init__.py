"""MoCI TradeStat MEIDB monthly HSN trade adapter (Wave 1: wt/adapter-tradestat)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .fetch import (
        FetchConfig,
        PortalAccessBlockedError,
        PortalEndpointError,
        TradeStatFetchError,
        TradeStatMeidbAdapter,
    )
    from .parse import PortalStamp, ReportKind

__all__ = [
    "EXPORT_ENDPOINT",
    "IMPORT_ENDPOINT",
    "MEIDB_ROOT",
    "PORTAL_BASE",
    "FetchConfig",
    "PortalAccessBlockedError",
    "PortalEndpointError",
    "PortalStamp",
    "ReportKind",
    "TradeStatFetchError",
    "TradeStatMeidbAdapter",
    "implied_unit_price_usd",
    "parse_artifact",
    "parse_portal_stamp",
    "probe",
    "taxonomy_for_period",
]

_LAZY_EXPORTS = {
    "EXPORT_ENDPOINT": ".fetch",
    "IMPORT_ENDPOINT": ".fetch",
    "MEIDB_ROOT": ".fetch",
    "PORTAL_BASE": ".fetch",
    "FetchConfig": ".fetch",
    "PortalAccessBlockedError": ".fetch",
    "PortalEndpointError": ".fetch",
    "TradeStatFetchError": ".fetch",
    "TradeStatMeidbAdapter": ".fetch",
    "probe": ".fetch",
    "PortalStamp": ".parse",
    "ReportKind": ".parse",
    "implied_unit_price_usd": ".parse",
    "parse_artifact": ".parse",
    "parse_portal_stamp": ".parse",
    "taxonomy_for_period": ".parse",
}


def __getattr__(name: str) -> Any:
    module_name = _LAZY_EXPORTS.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from importlib import import_module

    module = import_module(module_name, __name__)
    value = getattr(module, name)
    globals()[name] = value
    return value
