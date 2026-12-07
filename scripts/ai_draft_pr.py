#!/usr/bin/env python3
"""Offline-first Gemini structured-output helper for registry HSN candidates.

This script turns an extracted annual-report text file into a YAML draft tagged
``ai_draft_needs_human_review``. It never writes into a verified mapping file,
never invents an evidence quote, and never calls the network in offline replay
mode.

Live mode uses ``google-genai`` with a Pydantic response schema. The package is
imported lazily so the repository test suite and ``just check`` stay offline and
do not require the optional Google dependency. The API key is read from
``GEMINI_API_KEY`` and is never printed.

Offline replay mode::

    uv run python scripts/ai_draft_pr.py \\
        --report /tmp/annual_report_fy2025.txt \\
        --entity-id ent:cipla \\
        --offline-fixture /tmp/gemini_response.json \\
        --dry-run

A human must review every draft, replace the review status with
``human_verified``, add reviewer/date metadata, and run
``uv run python scripts/validate_registry.py --strict`` before the row can land.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Literal, Protocol

import yaml
from arthagraph_contracts.models import normalize_hsn_code
from pydantic import BaseModel, ConfigDict, field_validator, model_validator

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REGISTRY_DIR = REPO_ROOT / "registry"
DEFAULT_MODEL = "gemini-2.5-flash"

DRAFT_REVIEW_STATUS = "ai_draft_needs_human_review"

PAGE_RE = re.compile(r"\b(?:p{1,2}\.|page)\s*\d{1,4}\b", re.IGNORECASE)
URL_RE = re.compile(r"^https://\S+$")
ENTITY_ID_RE = re.compile(r"^ent:[a-z0-9]+(?:-[a-z0-9]+)*$")
SLUG_RE = re.compile(r"[^a-z0-9]+")

SYSTEM_PROMPT = """Extract candidate HS-code exposures from an Indian listed company annual report.

Rules:
1. Return only mappings explicitly supported by the supplied annual-report text.
2. Quote the annual report verbatim. The quote must be at least 40 characters and
   must contain the words or figures that justify the HSN exposure.
3. Record the annual report page as "p. <number>" or "page <number>".
4. Use the most specific published eight-digit ITC-HS code. Never invent a code.
5. Use exposure_role one of: manufacturer, exporter, importer, import_competing,
   user_industry, proxy.
6. Use itc_hs_2022 for annual reports published before April 2026 and itc_hs_2026
   only when the report states the new schedule applies.
7. Confidence tier is high only when the report names the product and the role
   directly. Use medium for a broader basket and low for a weak inference.
8. Return an empty mappings list when the report does not support a candidate.
"""


# ---------------------------------------------------------------------------
# Structured output schema
# ---------------------------------------------------------------------------


class DraftedMapping(BaseModel):
    """One model-generated candidate that a human must verify."""

    model_config = ConfigDict(extra="forbid", strict=True)

    entity_id: str
    hs_taxonomy: Literal["itc_hs_2022", "itc_hs_2026"]
    hsn_code: str
    exposure_role: Literal[
        "manufacturer",
        "exporter",
        "importer",
        "import_competing",
        "user_industry",
        "proxy",
    ]
    is_primary: bool
    confidence_tier: Literal["high", "medium", "low"]
    annual_report_page: str
    evidence_quote: str
    evidence_url: str

    @field_validator("hsn_code")
    @classmethod
    def _normalise_hsn(cls, value: str) -> str:
        try:
            normalised = normalize_hsn_code(value)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
        if len(normalised) != 8:
            raise ValueError("HSN code must resolve to eight digits")
        return normalised

    @field_validator("annual_report_page")
    @classmethod
    def _require_page(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if PAGE_RE.search(cleaned) is None:
            raise ValueError('annual_report_page must look like "p. 142" or "page 142"')
        return cleaned

    @field_validator("evidence_quote")
    @classmethod
    def _require_quote(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if len(cleaned) < 40:
            raise ValueError("evidence_quote must be at least 40 characters")
        return cleaned

    @field_validator("evidence_url")
    @classmethod
    def _require_https(cls, value: str) -> str:
        if URL_RE.fullmatch(value.strip()) is None:
            raise ValueError("evidence_url must be an https URL")
        return value.strip()

    @field_validator("entity_id")
    @classmethod
    def _require_entity_id(cls, value: str) -> str:
        if ENTITY_ID_RE.fullmatch(value) is None:
            raise ValueError("entity_id must match ent:<slug>")
        return value


class DraftResponse(BaseModel):
    """Structured response returned by Gemini."""

    model_config = ConfigDict(extra="forbid", strict=True)

    mappings: list[DraftedMapping]

    @model_validator(mode="after")
    def _require_unique_rows(self) -> DraftResponse:
        keys = {
            (row.entity_id, row.hs_taxonomy, row.hsn_code, row.exposure_role)
            for row in self.mappings
        }
        if len(keys) != len(self.mappings):
            raise ValueError("draft mappings must have unique (entity, taxonomy, HSN, role) keys")
        return self


class DraftConfigError(RuntimeError):
    """Raised when the optional Google client or its key is unavailable."""


class DraftValidationError(ValueError):
    """Raised when a model response fails registry or grounding checks."""


# ---------------------------------------------------------------------------
# Client protocol and lazy Google import
# ---------------------------------------------------------------------------


class _ModelsProtocol(Protocol):
    def generate_content(self, *, model: str, contents: object, config: object) -> object: ...


class GenerativeClient(Protocol):
    models: _ModelsProtocol


def build_client(api_key: str | None = None) -> GenerativeClient:
    """Build a ``google-genai`` client without importing the package at module load."""
    key = api_key or os.environ.get("GEMINI_API_KEY", "")
    if not key:
        raise DraftConfigError(
            "GEMINI_API_KEY is not set; use --offline-fixture for offline replay or export the key"
        )
    try:
        module = importlib.import_module("google.genai")
    except ImportError as exc:
        raise DraftConfigError(
            "google-genai is not installed; install it in an approved dependency change "
            "or use --offline-fixture"
        ) from exc
    client_class = getattr(module, "Client", None)
    if client_class is None:
        raise DraftConfigError("google-genai does not expose a Client class")
    return client_class(api_key=key)


def _generation_config() -> object:
    try:
        types_module = importlib.import_module("google.genai.types")
    except ImportError:
        # Offline tests inject a client and never need the optional package.
        return {
            "response_mime_type": "application/json",
            "response_schema": DraftResponse,
            "temperature": 0.0,
        }
    config_class = getattr(types_module, "GenerateContentConfig", None)
    if config_class is None:  # pragma: no cover - live mode only
        raise DraftConfigError("google-genai does not expose GenerateContentConfig")
    return config_class(
        response_mime_type="application/json",
        response_schema=DraftResponse,
        temperature=0.0,
    )


# ---------------------------------------------------------------------------
# Generation and parsing
# ---------------------------------------------------------------------------


def _parse_response(response: object) -> DraftResponse:
    parsed = getattr(response, "parsed", None)
    if isinstance(parsed, DraftResponse):
        return parsed
    if isinstance(parsed, dict):
        return DraftResponse.model_validate(parsed)
    text = getattr(response, "text", None)
    if isinstance(text, str) and text.strip():
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise DraftValidationError(f"Gemini response was not valid JSON: {exc}") from exc
        return DraftResponse.model_validate(payload)
    raise DraftValidationError("Gemini response contained neither parsed data nor JSON text")


def draft_candidates(
    report_text: str,
    *,
    entity_id: str,
    client: GenerativeClient | None = None,
    model: str = DEFAULT_MODEL,
) -> DraftResponse:
    """Call Gemini with a structured response schema and return validated candidates."""
    if ENTITY_ID_RE.fullmatch(entity_id) is None:
        raise DraftValidationError(f"invalid entity id: {entity_id!r}")
    if not report_text.strip():
        raise DraftValidationError("report text is empty")
    active_client = client or build_client()
    contents = [
        SYSTEM_PROMPT,
        f"Entity under review: {entity_id}",
        "Annual report text follows. Quote it verbatim in evidence_quote.\n",
        report_text,
    ]
    response = active_client.models.generate_content(
        model=model,
        contents=contents,
        config=_generation_config(),
    )
    result = _parse_response(response)
    for row in result.mappings:
        if row.entity_id != entity_id:
            raise DraftValidationError(
                f"model returned entity {row.entity_id!r}; expected {entity_id!r}"
            )
    ground_candidates(result, report_text)
    return result


def ground_candidates(result: DraftResponse, report_text: str) -> None:
    """Reject quotes that do not appear verbatim in the supplied report text."""
    haystack = " ".join(report_text.split()).casefold()
    for row in result.mappings:
        needle = " ".join(row.evidence_quote.split()).casefold()
        if needle not in haystack:
            raise DraftValidationError(
                f"evidence quote for {row.hsn_code} is not present verbatim in the report text"
            )


def candidates_from_fixture(path: Path) -> DraftResponse:
    """Load a recorded structured response for offline replay."""
    raw = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        payload: Any = json.loads(raw)
    else:
        payload = yaml.safe_load(raw)
    return DraftResponse.model_validate(payload)


# ---------------------------------------------------------------------------
# YAML rendering and safe writes
# ---------------------------------------------------------------------------


def _entity_slug(entity_id: str) -> str:
    return entity_id.removeprefix("ent:")


def _report_slug(report_name: str) -> str:
    stem = Path(report_name).stem.lower()
    slug = SLUG_RE.sub("-", stem).strip("-")
    return slug or "annual-report"


def default_draft_path(registry_dir: Path, entity_id: str, report_name: str) -> Path:
    return (
        registry_dir
        / "hsn_to_entity"
        / "drafts"
        / f"{_entity_slug(entity_id)}-{_report_slug(report_name)}.yaml"
    )


def render_draft_yaml(
    result: DraftResponse,
    *,
    source_report: str,
    model: str,
) -> str:
    """Render a deterministic draft YAML document with the AI review tag."""
    rows: list[dict[str, Any]] = []
    for row in sorted(result.mappings, key=lambda item: (item.hsn_code, item.exposure_role)):
        rows.append(
            {
                "entity_id": row.entity_id,
                "hs_taxonomy": row.hs_taxonomy,
                "hsn_code": row.hsn_code,
                "exposure_role": row.exposure_role,
                "is_primary": row.is_primary,
                "confidence_tier": row.confidence_tier,
                "annual_report_page": row.annual_report_page,
                "evidence_quote": row.evidence_quote,
                "evidence_url": row.evidence_url,
                "evidence_note": f"Annual report {row.annual_report_page}: {row.evidence_quote}",
                "review_status": DRAFT_REVIEW_STATUS,
            }
        )
    document = {
        "review_status": DRAFT_REVIEW_STATUS,
        "generated_by": "scripts/ai_draft_pr.py",
        "draft_model": model,
        "source_report": Path(source_report).name,
        "entity_id": rows[0]["entity_id"] if rows else "",
        "mappings": rows,
    }
    return yaml.safe_dump(document, sort_keys=False, allow_unicode=True, width=100)


def write_draft_yaml(
    result: DraftResponse,
    *,
    target: Path,
    source_report: str,
    model: str,
    force: bool = False,
    registry_dir: Path | None = None,
) -> Path:
    """Write a draft under ``registry/hsn_to_entity`` without touching verified rows."""
    if registry_dir is not None:
        allowed_root = (registry_dir / "hsn_to_entity" / "drafts").resolve()
        if not target.resolve().is_relative_to(allowed_root):
            raise DraftValidationError(
                f"draft target must live under {allowed_root}; refusing to write {target}"
            )
    content = render_draft_yaml(result, source_report=source_report, model=model)
    if target.exists():
        existing = target.read_text(encoding="utf-8")
        if "review_status: human_verified" in existing:
            raise DraftValidationError(f"refusing to overwrite a verified mapping file: {target}")
        if not force:
            raise FileExistsError(f"draft already exists: {target}; pass --force to regenerate")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return target


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Draft AI HSN candidates from an annual report. Writes only review-tagged YAML."
        ),
    )
    parser.add_argument(
        "--report", type=Path, required=True, help="plain-text annual report extract"
    )
    parser.add_argument(
        "--entity-id", required=True, help="registry entity id, for example ent:cipla"
    )
    parser.add_argument(
        "--registry",
        type=Path,
        default=DEFAULT_REGISTRY_DIR,
        help="registry directory (default: repository registry/)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="output YAML path (default: registry/hsn_to_entity/drafts/<entity>-<report>.yaml)",
    )
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Gemini model name")
    parser.add_argument(
        "--offline-fixture",
        type=Path,
        default=None,
        help="recorded structured response (JSON or YAML) for offline replay; no network call",
    )
    parser.add_argument("--force", action="store_true", help="overwrite an existing draft")
    parser.add_argument("--dry-run", action="store_true", help="print YAML without writing a file")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    report_text = args.report.read_text(encoding="utf-8")
    if args.offline_fixture is not None:
        result = candidates_from_fixture(args.offline_fixture)
        for row in result.mappings:
            if row.entity_id != args.entity_id:
                raise DraftValidationError(
                    f"fixture contains entity {row.entity_id!r}; expected {args.entity_id!r}"
                )
        ground_candidates(result, report_text)
    else:
        result = draft_candidates(report_text, entity_id=args.entity_id, model=args.model)

    target = args.out or default_draft_path(args.registry, args.entity_id, args.report.name)
    if args.dry_run:
        print(render_draft_yaml(result, source_report=args.report.name, model=args.model), end="")
        return 0
    written = write_draft_yaml(
        result,
        target=target,
        source_report=args.report.name,
        model=args.model,
        force=args.force,
        registry_dir=args.registry,
    )
    print(f"draft written: {written}")
    print("next: a named human must verify every row and run validate_registry.py --strict")
    return 0


__all__ = [
    "DEFAULT_MODEL",
    "DRAFT_REVIEW_STATUS",
    "DraftConfigError",
    "DraftResponse",
    "DraftValidationError",
    "DraftedMapping",
    "build_client",
    "candidates_from_fixture",
    "default_draft_path",
    "draft_candidates",
    "ground_candidates",
    "main",
    "render_draft_yaml",
    "write_draft_yaml",
]

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (DraftConfigError, DraftValidationError, FileExistsError) as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(2) from error
