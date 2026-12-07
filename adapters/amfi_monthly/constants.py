"""Shared public constants for the AMFI monthly adapter."""

from __future__ import annotations

from arthagraph_contracts import Cadence, LicenseId

SOURCE_ID = "amfi_monthly"
ADAPTER_VERSION = "0.1.0"
CADENCE = Cadence.MONTHLY
LICENSE_ID = LicenseId.UPSTREAM_ATTRIBUTED_NONCOMMERCIAL_RESEARCH

AMFI_INDEX_URL = "https://www.amfiindia.com/research-information/amfi-monthly"
AMFI_PORTAL_HOST = "portal.amfiindia.com"

USER_AGENT = (
    "ArthaGraphResearch/0.1 "
    "(+https://github.com/cryptus-neoxys/arthagraph; contact via GitHub issues)"
)
POLITE_DELAY_SECONDS = 3.0
REQUEST_TIMEOUT_SECONDS = 30.0
MAX_RETRIES = 2

__all__ = [
    "ADAPTER_VERSION",
    "AMFI_INDEX_URL",
    "AMFI_PORTAL_HOST",
    "CADENCE",
    "LICENSE_ID",
    "MAX_RETRIES",
    "POLITE_DELAY_SECONDS",
    "REQUEST_TIMEOUT_SECONDS",
    "SOURCE_ID",
    "USER_AGENT",
]
