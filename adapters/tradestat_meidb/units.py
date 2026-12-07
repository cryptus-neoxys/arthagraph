"""UN/CEFACT unit normalisation for MoCI TradeStat MEIDB quantity columns.

TradeStat publishes quantity units as free-text labels (``KGS``, ``TON``,
``NOS``, ...). The contract only accepts :class:`~arthagraph_contracts.models.UnitCode`
values, so every label is mapped explicitly here. Unknown labels are rejected
instead of guessed: a wrong unit silently corrupts implied unit prices.
"""

from __future__ import annotations

from arthagraph_contracts.models import UnitCode

# Canonical UN/CEFACT codes and the labels TradeStat has used for them.
_UNIT_ALIASES: dict[str, UnitCode] = {
    # Mass
    "KG": UnitCode.KGM,
    "KGS": UnitCode.KGM,
    "KILOGRAM": UnitCode.KGM,
    "KILOGRAMS": UnitCode.KGM,
    "KILO": UnitCode.KGM,
    "KILOS": UnitCode.KGM,
    "GRM": UnitCode.GRM,
    "GMS": UnitCode.GRM,
    "GM": UnitCode.GRM,
    "GRAM": UnitCode.GRM,
    "GRAMS": UnitCode.GRM,
    "TNE": UnitCode.TNE,
    "TON": UnitCode.TNE,
    "TONS": UnitCode.TNE,
    "TONNE": UnitCode.TNE,
    "TONNES": UnitCode.TNE,
    "MT": UnitCode.TNE,
    "MTS": UnitCode.TNE,
    "METRIC TON": UnitCode.TNE,
    "METRIC TONS": UnitCode.TNE,
    "METRIC TONNE": UnitCode.TNE,
    "METRIC TONNES": UnitCode.TNE,
    # Count
    "NOS": UnitCode.NOS,
    "NO": UnitCode.NOS,
    "NUM": UnitCode.NOS,
    "NUMBER": UnitCode.NOS,
    "NUMBERS": UnitCode.NOS,
    "PCS": UnitCode.NOS,
    "PIECE": UnitCode.NOS,
    "PIECES": UnitCode.NOS,
    "UNIT": UnitCode.NOS,
    "UNITS": UnitCode.NOS,
    "UNT": UnitCode.UNT,
    "DOZ": UnitCode.DOZ,
    "DOZEN": UnitCode.DOZ,
    "DOZENS": UnitCode.DOZ,
    "SET": UnitCode.SET,
    "SETS": UnitCode.SET,
    # Volume and length
    "LTR": UnitCode.LTR,
    "LITRE": UnitCode.LTR,
    "LITRES": UnitCode.LTR,
    "LITER": UnitCode.LTR,
    "LITERS": UnitCode.LTR,
    "MLT": UnitCode.MLT,
    "ML": UnitCode.MLT,
    "MILLILITRE": UnitCode.MLT,
    "MILLILITRES": UnitCode.MLT,
    "MTR": UnitCode.MTR,
    "METRE": UnitCode.MTR,
    "METRES": UnitCode.MTR,
    "METER": UnitCode.MTR,
    "METERS": UnitCode.MTR,
    "SQM": UnitCode.SQM,
    "SQUARE METRE": UnitCode.SQM,
    "SQUARE METRES": UnitCode.SQM,
    "SQUARE METER": UnitCode.SQM,
    "SQUARE METERS": UnitCode.SQM,
}

# TradeStat also publishes labels whose UN/CEFACT codes (CBM, THD, PRS, CTM,
# CRT, KWH, GRS, CAR, TKW, GIF) are absent from the frozen contract ``UnitCode``
# enum. They deliberately stay unmapped: guessing a near-equivalent code would
# corrupt quantities and implied unit prices. Map them only after the contract
# adds those codes.

_UNIT_CODES = {member.value for member in UnitCode}


def _normalise_label(value: str) -> str:
    compact = " ".join(value.replace("\xa0", " ").split())
    return compact.upper().strip(" .")


def normalize_unit_code(value: str) -> UnitCode | None:
    """Return the UN/CEFACT unit code for one TradeStat unit label.

    Returns ``None`` when the label is not a known unit. The parser treats that
    as a hard skip: publishing a guessed unit would corrupt every implied unit
    price derived from the row.
    """

    if not isinstance(value, str):
        return None
    label = _normalise_label(value)
    if not label:
        return None
    if label in _UNIT_CODES:
        return UnitCode(label)
    return _UNIT_ALIASES.get(label)


__all__ = ["normalize_unit_code"]
