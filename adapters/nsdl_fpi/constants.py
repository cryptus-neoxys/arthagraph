"""Shared constants for the NSDL fortnightly FPI adapter."""

from __future__ import annotations

from arthagraph_contracts import Cadence, LicenseId

SOURCE_ID = "nsdl_fpi_sectoral"
CADENCE = Cadence.FORTNIGHTLY
LICENSE_ID = LicenseId.UPSTREAM_ATTRIBUTED_NONCOMMERCIAL_RESEARCH
LICENSE_TAG = LICENSE_ID.value

SELECTION_URL = "https://www.fpi.nsdl.co.in/web/Reports/FPI_Fortnightly_Selection.aspx"
STATIC_BASE_URL = "https://www.fpi.nsdl.co.in/web/"
PORTAL_URL = "https://www.fpi.nsdl.co.in/"
SOURCE_AUTHORITY = "National Securities Depository Limited"

USER_AGENT = (
    "ArthaGraph-NSDL-FPI-Adapter/0.1 "
    "(+https://github.com/cryptus-neoxys/arthagraph; "
    "contact: https://github.com/cryptus-neoxys/arthagraph/issues)"
)
REQUEST_TIMEOUT_SECONDS = 30.0
POLITE_INTERVAL_SECONDS = 3.0
MAX_RETRIES = 2
BACKOFF_SECONDS = 1.0
ADAPTER_VERSION = "0.1.0"
PARSER_VERSION = "0.1.0"

# The frozen ParseResult key grammar is written for TradeStat, but it is the
# only grammar available to every adapter. FPI capital entering India is
# therefore published under the ``import`` namespace with an ``fpi_`` prefix.
GRAND_TOTAL_NAMESPACE = "import"
GRAND_TOTAL_PREFIX = "fpi"
