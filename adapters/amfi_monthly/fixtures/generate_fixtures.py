"""Deterministic synthetic AMFI monthly workbook fixtures.

Run ``uv run python adapters/amfi_monthly/fixtures/generate_fixtures.py`` to
regenerate the committed ``.xlsx`` files. The writer uses only the standard
library so the fixtures stay reproducible without adding a spreadsheet writer
dependency.
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Iterable, Sequence
from pathlib import Path
from xml.sax.saxutils import escape

FIXTURE_NAMES = (
    "amfi_monthly_standard.xlsx",
    "amfi_monthly_shifted.xlsx",
)

Cell = str | int | float | None
Sheet = tuple[str, list[list[Cell]], list[str]]

_XML_HEADER = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'


def _column_letter(index: int) -> str:
    letters = ""
    value = index
    while True:
        value, remainder = divmod(value, 26)
        letters = chr(ord("A") + remainder) + letters
        if value == 0:
            return letters


def _cell_xml(reference: str, value: Cell) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, str):
        return (
            f'<c r="{reference}" t="inlineStr"><is>'
            f'<t xml:space="preserve">{escape(value)}</t></is></c>'
        )
    number = repr(value)
    return f'<c r="{reference}"><v>{number}</v></c>'


def _sheet_xml(rows: Sequence[Sequence[Cell]], merges: Iterable[str]) -> str:
    row_xml: list[str] = []
    for row_index, row in enumerate(rows, start=1):
        cells = "".join(
            _cell_xml(f"{_column_letter(column_index)}{row_index}", value)
            for column_index, value in enumerate(row)
        )
        if cells:
            row_xml.append(f'<row r="{row_index}">{cells}</row>')
    merge_list = list(merges)
    merge_xml = ""
    if merge_list:
        merge_xml = (
            f'<mergeCells count="{len(merge_list)}">'
            + "".join(f'<mergeCell ref="{reference}"/>' for reference in merge_list)
            + "</mergeCells>"
        )
    return (
        f"{_XML_HEADER}\n"
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<sheetData>{''.join(row_xml)}</sheetData>{merge_xml}</worksheet>"
    )


def _content_types_xml(sheet_count: int) -> str:
    overrides = [
        (
            '<Override PartName="/xl/workbook.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.'
            'spreadsheetml.sheet.main+xml"/>'
        ),
        (
            '<Override PartName="/xl/styles.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.'
            'spreadsheetml.styles+xml"/>'
        ),
    ]
    overrides.extend(
        (
            f'<Override PartName="/xl/worksheets/sheet{index}.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.'
            'spreadsheetml.worksheet+xml"/>'
        )
        for index in range(1, sheet_count + 1)
    )
    return (
        f"{_XML_HEADER}\n"
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        f"{''.join(overrides)}</Types>"
    )


def _workbook_xml(sheets: Sequence[Sheet]) -> str:
    sheet_entries = "".join(
        f'<sheet name="{escape(name)}" sheetId="{index}" r:id="rId{index}"/>'
        for index, (name, _, _) in enumerate(sheets, start=1)
    )
    return (
        f"{_XML_HEADER}\n"
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f"<sheets>{sheet_entries}</sheets></workbook>"
    )


def _workbook_relationships_xml(sheet_count: int) -> str:
    relationships = [
        (
            f'<Relationship Id="rId{index}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/'
            'relationships/worksheet" '
            f'Target="worksheets/sheet{index}.xml"/>'
        )
        for index in range(1, sheet_count + 1)
    ]
    relationships.append(
        '<Relationship Id="rIdStyles" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
        'Target="styles.xml"/>'
    )
    return (
        f"{_XML_HEADER}\n"
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f"{''.join(relationships)}</Relationships>"
    )


def _root_relationships_xml() -> str:
    return (
        f"{_XML_HEADER}\n"
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
        'officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    )


def _styles_xml() -> str:
    return (
        f"{_XML_HEADER}\n"
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>'
        '<fills count="1"><fill><patternFill patternType="none"/></fill></fills>'
        '<borders count="1"><border/></borders>'
        '<cellStyleXfs count="1">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0"/>'
        "</cellStyleXfs>"
        '<cellXfs count="1">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        "</cellXfs>"
        '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
        "</styleSheet>"
    )


def _xlsx_bytes(sheets: Sequence[Sheet]) -> bytes:
    parts: dict[str, str] = {
        "[Content_Types].xml": _content_types_xml(len(sheets)),
        "_rels/.rels": _root_relationships_xml(),
        "xl/workbook.xml": _workbook_xml(sheets),
        "xl/_rels/workbook.xml.rels": _workbook_relationships_xml(len(sheets)),
        "xl/styles.xml": _styles_xml(),
    }
    for index, (_, rows, merges) in enumerate(sheets, start=1):
        parts[f"xl/worksheets/sheet{index}.xml"] = _sheet_xml(rows, merges)

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(parts):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            info.create_system = 0
            archive.writestr(info, parts[name].encode("utf-8"))
    return buffer.getvalue()


def _header_row(month: str, year: int) -> list[Cell]:
    return [
        "Sr",
        "Scheme Name",
        f"No. of Schemes as on {month} 30, {year}",
        f"No. of Folios as on {month} 30, {year}",
        f"Funds Mobilized for the month of {month} {year} (INR in crore)",
        f"Repurchase/ Redemption for the month of {month} {year} (INR in crore)",
        f"Net Inflow (+ve)/Outflow (-ve) for the month of {month} {year} (INR in crore)",
        f"Net Assets Under Management as on {month} 30, {year} (INR in crore)",
        f"Average Net Assets Under Management for the month {month} {year} (INR in crore)",
    ]


def _standard_sheets() -> list[Sheet]:
    report: list[list[Cell]] = [
        ["Monthly Report for the month of April 2025", "", "", "", "", "", "", "", ""],
        _header_row("April", 2025),
        ["A", "Open ended Schemes", "", "", "", "", "", "", ""],
        ["I", "Income/Debt Oriented Schemes", "", "", "", "", "", "", ""],
        ["i", "Liquid Fund", 37, 1912584, 507349.9, 388693.46, 1000, 50000, 51000],
        ["ii", "Corporate Bond Fund", 24, 534052, 12529.96, 9071.55, -200, 30000, 31000],
        ["", "Sub Total - I", "", "", "", "", 800, 80000, 82000],
        ["II", "Growth/Equity Oriented Schemes", "", "", "", "", "", "", ""],
        ["i", "Large Cap Fund", 30, 374519, 8021.4, 5350.2, 500, 100000, 99000],
        ["ii", "Small Cap Fund", 28, 307168, 9000.1, 5000.2, 300, 60000, 59000],
        ["iii", "Sectoral/Thematic Funds", 12, 470339, 2000.9, 1500.1, 200, 40000, 39000],
        ["", "Sub Total - II", "", "", "", "", 1000, 200000, 197000],
        ["III", "Hybrid Schemes", "", "", "", "", "", "", ""],
        ["i", "Arbitrage Fund", 10, 213013, 11790.4, 9000.2, 150, 25000, 24500],
        ["", "Sub Total - III", "", "", "", "", 150, 25000, 24500],
        ["V", "Other Schemes", "", "", "", "", "", "", ""],
        ["i", "Index Funds", 20, 292205, 1555.4, 1200.2, 100, 20000, 19500],
        ["ii", "Equity ETF", 8, 120000, 900.2, 700.1, 75, 15000, 14800],
        ["iii", "GOLD ETF", 4, 61422, 300.1, 250.9, 50, 10000, 9800],
        ["", "Sub Total - V", "", "", "", "", 225, 45000, 44100],
        ["", "Total A-Open ended Schemes", "", "", "", "", 2175, 350000, 347600],
        ["B", "Close Ended Schemes", "", "", "", "", "", "", ""],
        ["I", "Income/Debt Oriented Schemes", "", "", "", "", "", "", ""],
        ["i", "Fixed Term Plan", 5, 15106, 120.2, 130.4, -10, 500, 480],
        ["", "Total B -Close ended Schemes", "", "", "", "", -10, 500, 480],
        ["", "Grand Total", "", "", "", "", 2165, 350500, 348000],
        ["", "Fund of Funds Scheme (Domestic) **", "", "", "", "", 25, 3000, 2900],
        [
            "",
            "SIP Contribution for the month of April 2025 (INR in crore)",
            "",
            "",
            "",
            "",
            26000,
            "",
            "",
        ],
        [
            "",
            "** Data in respect Fund of Funds Domestic is shown for information only. "
            "The same is included in the respective underlying schemes.",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
        ],
    ]
    new_schemes: list[list[Cell]] = [
        ["NEW SCHEMES LAUNCHED DURING APRIL 2025 (ALLOTMENT COMPLETED)", "", "", ""],
        ["", "", "", ""],
        ["", "Open End", "", "Total"],
        ["", "No. of Schemes", "Funds mobilized", "Funds mobilized"],
        ["A. Income/Debt Oriented Schemes", "", "", ""],
        ["Overnight Fund", 1, 53, 53],
        ['Subtotal "A"', 1, 53, 53],
    ]
    return [
        ("Apr 25", report, ["A1:I1"]),
        ("New Schemes", new_schemes, ["A1:D1"]),
    ]


def _shifted_sheets() -> list[Sheet]:
    report: list[list[Cell]] = [
        [
            "Monthly Report for the month of October 2026",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
        ],
        [
            "Scheme Category",
            "",
            "Flows",
            "",
            "Amounts in INR crore",
            "",
            "",
            "",
        ],
        [
            "",
            "",
            "Scheme Category",
            "No. of Schemes",
            "Funds Mobilized",
            "Net Inflow (+ve)/Outflow (-ve) for the month of October 2026 (INR in crore)",
            "Net Assets Under Management as on October 31, 2026 (INR in crore)",
            "Average Net Assets Under Management for the month October 2026 (INR in crore)",
        ],
        ["A", "", "Open ended Schemes", "", "", "", "", ""],
        ["I", "", "Debt Schemes", "", "", "", "", ""],
        ["i", "", "Overnight Fund", 40, 728355.9, 400, 20000, 20500],
        ["ii", "", "Liquid Fund", 44, 580700.8, 600, 30000, 30500],
        ["xvii", "", "Sectoral Fund", 3, 5000.2, 100, 5000, 5100],
        ["", "", "Sub Total - I", "", "", 1100, 55000, 56100],
        ["II", "", "Equity Schemes", "", "", "", "", ""],
        ["i", "", "Large Cap Fund", 40, 200000.2, 700, 80000, 79000],
        ["ii", "", "Sectoral Fund", 10, 40000.5, 300, 20000, 19500],
        ["iii", "", "Thematic Fund", 9, 30000.7, 200, 15000, 14800],
        ["", "", "Sub Total - II", "", "", 1200, 115000, 113300],
        ["III", "", "Hybrid Schemes", "", "", "", "", ""],
        ["i", "", "Arbitrage Fund", 12, 100000.4, 250, 18000, 17600],
        ["", "", "Sub Total - III", "", "", 250, 18000, 17600],
        ["V", "", "Solution Oriented Schemes", "", "", "", "", ""],
        ["i", "", "Retirement Fund", 6, 25000.1, 50, 4000, 3900],
        ["", "", "Sub Total - V", "", "", 50, 4000, 3900],
        ["VI", "", "Index Funds", "", "", "", "", ""],
        ["i", "", "Equity Funds", 18, 150000.2, 150, 12000, 11800],
        ["ii", "", "Debt Funds", 8, 50000.3, 50, 6000, 5900],
        ["", "", "Sub Total - VI", "", "", 200, 18000, 17700],
        ["VII", "", "Exchange Traded Funds (ETFs)", "", "", "", "", ""],
        ["i", "", "Equity ETF", 10, 200000.2, 200, 25000, 24500],
        ["ii", "", "Debt ETF", 5, 60000.4, 50, 7000, 6900],
        ["iii", "", "Gold ETF", 4, 80000.1, 80, 9000, 8800],
        ["", "", "Sub Total - VII", "", "", 330, 41000, 40200],
        ["", "", "Total A-Open ended Schemes", "", "", 3130, 251000, 248800],
        ["B", "", "Close Ended Schemes", "", "", "", "", ""],
        ["I", "", "Income/Debt Oriented Schemes", "", "", "", "", ""],
        ["i", "", "Fixed Term Plan", 5, 1200.3, -20, 1000, 980],
        ["", "", "Total B -Close ended Schemes", "", "", -20, 1000, 980],
        ["", "", "Grand Total", "", "", 3110, 252000, 249780],
        ["", "", "Fund of Funds Scheme (Domestic) **", "", "", 40, 5000, 4900],
        [
            "",
            "",
            "SIP Contribution for the month of October 2026 (INR in crore)",
            "",
            "",
            31000,
            "",
            "",
        ],
        [
            "",
            "",
            "** Data in respect Fund of Funds Domestic is shown for information only.",
            "",
            "",
            "",
            "",
            "",
        ],
    ]
    return [
        (
            "MCR_MonthlyReport",
            report,
            ["A1:H1", "A2:B2", "C2:D2", "E2:H2"],
        ),
        (
            "NSR",
            [
                ["Type and Category of the Scheme", "Name of the Schemes", "No. of Schemes", ""],
                ["", "Open-ended schemes", "", ""],
                ["Liquid Fund", "Carnelian Liquid Fund", 1, 23],
            ],
            ["A1:D1"],
        ),
    ]


def build_fixture_bytes() -> dict[str, bytes]:
    """Return the deterministic bytes for each committed fixture."""
    return {
        "amfi_monthly_standard.xlsx": _xlsx_bytes(_standard_sheets()),
        "amfi_monthly_shifted.xlsx": _xlsx_bytes(_shifted_sheets()),
    }


def build_all(out_dir: Path) -> dict[str, bytes]:
    """Write both fixtures into ``out_dir`` and return their bytes."""
    out_dir.mkdir(parents=True, exist_ok=True)
    payloads = build_fixture_bytes()
    for name, payload in payloads.items():
        (out_dir / name).write_bytes(payload)
    return payloads


def main() -> int:
    fixture_dir = Path(__file__).resolve().parent
    payloads = build_all(fixture_dir)
    for name, payload in sorted(payloads.items()):
        print(f"{name}  {len(payload)} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
