#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = ROOT / "verification" / "tradestat_session"
TOOL_DIR = ROOT / "verification" / ".tools"
TOOL_PATH = TOOL_DIR / "tla2tools.jar"
# v1.8.0 was re-uploaded under the same tag. Pin the asset ID as well as the
# checksum so a replacement cannot silently change the verifier's input.
TOOL_URL = "https://api.github.com/repos/tlaplus/tlaplus/releases/assets/888255022"
TOOL_SHA256 = "b6cd3c359d6b9f5ee8af6699fb8e0e87606cbbff644954fbe79fd8f4b68da6f7"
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
    with httpx.Client(
        timeout=60,
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT, "Accept": "application/octet-stream"},
    ) as client:
        response = client.get(TOOL_URL)
        response.raise_for_status()
        payload = response.content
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
