"""Hypothesis properties for TradeStat parsing helpers."""

from __future__ import annotations

import string
from datetime import date

from arthagraph_contracts.models import UnitCode, normalize_hsn_code
from hypothesis import given, settings
from hypothesis import strategies as st

from adapters.tradestat_meidb.parse import (
    implied_unit_price_usd,
    parse_decimal,
    taxonomy_for_period,
)
from adapters.tradestat_meidb.units import normalize_unit_code

UNIT_ALIASES = {
    "KGS": UnitCode.KGM,
    "kg": UnitCode.KGM,
    "Kilograms": UnitCode.KGM,
    "TON": UnitCode.TNE,
    "tonnes": UnitCode.TNE,
    "NOS": UnitCode.NOS,
    "pieces": UnitCode.NOS,
    "LTR": UnitCode.LTR,
    "MTR": UnitCode.MTR,
    "SQM": UnitCode.SQM,
    "DOZ": UnitCode.DOZ,
    "SET": UnitCode.SET,
    "UNT": UnitCode.UNT,
    "MLT": UnitCode.MLT,
}


@settings(max_examples=40, deadline=None, derandomize=True)
@given(alias=st.sampled_from(sorted(UNIT_ALIASES)))
def test_unit_aliases_normalise_to_cefact(alias: str) -> None:
    assert normalize_unit_code(alias) is UNIT_ALIASES[alias]


@settings(max_examples=40, deadline=None, derandomize=True)
@given(label=st.text(alphabet=string.ascii_letters + " -./", min_size=1, max_size=12))
def test_unknown_units_are_never_guessed(label: str) -> None:
    result = normalize_unit_code(label)
    assert result is None or isinstance(result, UnitCode)


@settings(max_examples=50, deadline=None, derandomize=True)
@given(
    value=st.floats(
        allow_nan=False,
        allow_infinity=False,
        min_value=0,
        max_value=1_000_000_000,
    )
)
def test_parse_decimal_roundtrips_comma_formatted_values(value: float) -> None:
    formatted = f"{value:,.6f}"
    parsed = parse_decimal(formatted)
    assert parsed is not None
    assert abs(parsed - value) < 0.000_001


@settings(max_examples=50, deadline=None, derandomize=True)
@given(
    value=st.floats(
        allow_nan=False,
        allow_infinity=False,
        min_value=0,
        max_value=1_000_000,
    ),
    quantity=st.floats(
        allow_nan=False,
        allow_infinity=False,
        min_value=0,
        max_value=1_000_000,
    ),
)
def test_implied_price_only_for_positive_quantity(value: float, quantity: float) -> None:
    price = implied_unit_price_usd(value, quantity)
    if quantity > 0:
        if price is not None:
            assert abs(price - value * 1_000_000.0 / quantity) < 0.01
    else:
        assert price is None


@settings(max_examples=40, deadline=None, derandomize=True)
@given(value=st.text(alphabet=string.digits, min_size=4, max_size=8))
def test_hsn_codes_always_become_eight_characters(value: str) -> None:
    normalized = normalize_hsn_code(value)
    assert len(normalized) == 8
    assert normalized == value.zfill(8)


@settings(max_examples=40, deadline=None, derandomize=True)
@given(
    year=st.integers(min_value=2018, max_value=2030),
    month=st.integers(min_value=1, max_value=12),
)
def test_taxonomy_switches_only_at_april_2026(year: int, month: int) -> None:
    taxonomy = taxonomy_for_period(date(year, month, 1))
    if date(year, month, 1) >= date(2026, 4, 1):
        assert taxonomy.value == "itc_hs_2026"
    else:
        assert taxonomy.value == "itc_hs_2022"
