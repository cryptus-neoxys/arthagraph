#!/usr/bin/env python3
"""Run the TradeStat session model, then replay both past bugs.

The fixed model must pass. Each buggy configuration must fail on the named
invariant; a buggy run that passes means the model stopped describing the bug.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = ROOT / "verification" / "tradestat_session"
TOOL_DIR = ROOT / "verification" / ".tools"
TOOL_PATH = TOOL_DIR / "tla2tools.jar"
TOOL_URL = "https://github.com/tlaplus/tlaplus/releases/download/v1.8.0/tla2tools.jar"
TOOL_SHA256 = "28db9aefb82351b746c3d87cfab58a9c82ae704ebcc9ee7544b79e68462d6f1b"
USER_AGENT = "ArthaGraph-Verify/1.0 (+https://github.com/cryptus-neoxys/arthagraph)"


def _java() -> str:
    candidates = [
        shutil.which("java"),
        "/opt/homebrew/opt/openjdk/bin/java",
    ]
    java_home = os.environ.get("JAVA_HOME")
    if java_home:
        candidates.append(str(Path(java_home) / "bin" / "java"))
    for candidate in candidates:
        if not candidate:
            continue
        result = subprocess.run(
            [candidate, "-version"], capture_output=True, text=True, check=False
        )
        if result.returncode == 0:
            return candidate
    raise SystemExit("Java 21 is required; install a JDK or use the CI formal job.")


def _ensure_tool() -> Path:
    if TOOL_PATH.is_file():
        digest = hashlib.sha256(TOOL_PATH.read_bytes()).hexdigest()
        if digest == TOOL_SHA256:
            return TOOL_PATH
    TOOL_DIR.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(TOOL_URL, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=120) as response:  # noqa: S310
        payload = response.read()
    digest = hashlib.sha256(payload).hexdigest()
    if digest != TOOL_SHA256:
        raise SystemExit(f"tla2tools.jar checksum mismatch: {digest}")
    TOOL_PATH.write_bytes(payload)
    return TOOL_PATH


def _run(java: str, tool: Path, config: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            java,
            "-cp",
            str(tool),
            "tlc2.TLC",
            "-config",
            config,
            "TradeStatSession.tla",
            "-workers",
            "1",
        ],
        cwd=MODEL_DIR,
        text=True,
        capture_output=True,
        timeout=120,
        check=False,
    )


def _check(result: subprocess.CompletedProcess[str], *, fixed: bool, expected: str) -> bool:
    output = result.stdout + result.stderr
    if fixed:
        return result.returncode == 0 and "No error has been found" in output
    return result.returncode != 0 and expected in output


def main() -> int:
    java = _java()
    tool = _ensure_tool()
    cases = (
        ("Fixed.cfg", True, "No error has been found"),
        ("BuggyToken.cfg", False, "Invariant NoStaleTokenReuse is violated."),
        ("BuggyGeo.cfg", False, "Invariant CheckpointOnlyData is violated."),
    )
    failed = False
    for config, fixed, expected in cases:
        result = _run(java, tool, config)
        ok = _check(result, fixed=fixed, expected=expected)
        print(f"{config}: {'pass' if ok else 'FAIL'}")
        if not ok:
            failed = True
            output = (result.stdout + result.stderr).splitlines()
            print("\n".join(output[-30:]))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
