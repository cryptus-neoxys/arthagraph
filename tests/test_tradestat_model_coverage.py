"""Keep the model README pointing at symbols that still exist in the adapter."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "verification" / "tradestat_session" / "README.md"
SOURCES = (
    ROOT / "adapters" / "tradestat_meidb" / "fetch.py",
    ROOT / "adapters" / "tradestat_meidb" / "parse.py",
)


def test_model_code_table_symbols_exist() -> None:
    table = README.read_text(encoding="utf-8")
    symbols = set(re.findall(r"`(_[a-z][a-z0-9_]+)`", table))
    assert symbols
    source = "\n".join(path.read_text(encoding="utf-8") for path in SOURCES)
    missing = sorted(symbol for symbol in symbols if symbol not in source)
    assert not missing, f"model README references missing symbols: {missing}"
