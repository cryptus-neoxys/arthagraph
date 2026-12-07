"""Registry data, strict validator, and offline AI-draft tests."""

from __future__ import annotations

import csv
import json
import re
import shutil
import urllib.error
from pathlib import Path
from typing import Any

import pytest
import yaml
from arthagraph_contracts.models import compute_isin_check_digit, validate_isin

from scripts import ai_draft_pr as draft
from scripts import validate_registry as registry_validator

REPO_ROOT = Path(__file__).resolve().parents[1]
REGISTRY = REPO_ROOT / "registry"

CIN_RE = re.compile(r"^[LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6}$")
HSN_RE = re.compile(r"^\d{8}$")
SEBI_LABELS = {
    "Communication Services",
    "Consumer Discretionary",
    "Consumer Staples",
    "Energy",
    "Financials",
    "Health Care",
    "Industrials",
    "Information Technology",
    "Materials",
    "Real Estate",
    "Utilities",
}

REPORT_TEXT = (
    "Consolidated segment disclosure. Our formulations business manufactures and "
    "sells finished dosage forms for retail sale across India and regulated markets. "
    "Revenue from other medicaments put up for retail sale was 12,345 crore rupees. "
    "The company also operates contract manufacturing facilities for innovator customers."
)
QUOTE = (
    "Our formulations business manufactures and sells finished dosage forms for "
    "retail sale across India and regulated markets."
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        fields = list(reader.fieldnames or [])
        return fields, list(reader)


def _write_csv(path: Path, fields: list[str], rows: list[dict[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _copy_registry(tmp_path: Path) -> Path:
    target = tmp_path / "registry"
    shutil.copytree(REGISTRY, target)
    return target


def _codes(issues: list[registry_validator.Issue]) -> set[str]:
    return {issue.code for issue in issues}


def _errors(issues: list[registry_validator.Issue]) -> list[registry_validator.Issue]:
    return [issue for issue in issues if issue.severity == "error"]


def _candidate(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "entity_id": "ent:cipla",
        "hs_taxonomy": "itc_hs_2022",
        "hsn_code": "30043990",
        "exposure_role": "manufacturer",
        "is_primary": True,
        "confidence_tier": "high",
        "annual_report_page": "p. 142",
        "evidence_quote": QUOTE,
        "evidence_url": "https://www.cipla.com/investors",
    }
    values.update(overrides)
    return values


class FakeModels:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = payload
        self.calls: list[dict[str, Any]] = []

    def generate_content(self, *, model: str, contents: object, config: object) -> object:
        self.calls.append({"model": model, "contents": contents, "config": config})
        response = type("FakeResponse", (), {"parsed": self.payload})()
        return response


class FakeClient:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.models = FakeModels(payload)


# ---------------------------------------------------------------------------
# Seed data
# ---------------------------------------------------------------------------


def test_required_registry_files_exist() -> None:
    for relative in (
        "LICENSE-DATA",
        "sectors.yaml",
        "entities_nifty500.csv",
        "hsn_concordance.csv",
        "hsn_to_entity/chemicals.yaml",
        "hsn_to_entity/pharma.yaml",
    ):
        assert (REGISTRY / relative).is_file(), relative


def test_license_is_odbl_with_attribution() -> None:
    text = (REGISTRY / "LICENSE-DATA").read_text(encoding="utf-8")
    assert "Open Database License (ODbL) v1.0" in text
    assert "ArthaGraph Registry Data" in text
    assert "https://github.com/cryptus-neoxys/arthagraph" in text
    assert "Required attribution notice" in text


def test_sector_taxonomy_has_26_canonical_keys() -> None:
    data = yaml.safe_load((REGISTRY / "sectors.yaml").read_text(encoding="utf-8"))
    sectors = data["sectors"]
    assert len(sectors) == 26
    ids = [sector["sector_id"] for sector in sectors]
    assert len(set(ids)) == 26
    assert all(sector_id.startswith("sec:") for sector_id in ids)
    assert all(
        sector_id == f"sec:{sector['slug']}" for sector_id, sector in zip(ids, sectors, strict=True)
    )
    assert data["review_status"] == "human_verified"
    assert all(
        sector.get("review_status", data["review_status"]) == "human_verified" for sector in sectors
    )
    assert all(sector["nsdl_labels"] and sector["amfi_labels"] for sector in sectors)
    assert {sector["sebi_macro_label"] for sector in sectors} <= SEBI_LABELS
    aliases = [alias.casefold() for sector in sectors for alias in sector["aliases"]]
    assert len(aliases) == len(set(aliases))


def test_live_nsdl_2026_11_30_has_no_lossy_sector_aliasing() -> None:
    from adapters.nsdl_fpi.parse import parse_report

    fixture = REPO_ROOT / "adapters" / "nsdl_fpi" / "fixtures" / "nsdl_fortnightly_2026-11-30.html"
    result = parse_report(
        fixture,
        "prov:nsdl_fpi_sectoral:2026-11-30",
        sector_registry=REGISTRY / "sectors.yaml",
    )

    assert result.skipped_row_count == 0
    merged_warnings = " ".join(result.warnings)
    assert "Sovereign" not in merged_warnings
    assert "Forest Materials" not in merged_warnings
    assert "Diversified" not in merged_warnings
    counts: dict[str, int] = {}
    for row in result.rows:
        counts[row.canonical_sector_id] = counts.get(row.canonical_sector_id, 0) + 1

    assert counts["sec:sovereign"] == 3
    assert counts["sec:forest-materials"] == 3
    assert counts["sec:diversified"] == 3
    assert counts["sec:financial-services"] == 3
    assert counts["sec:metals-mining"] == 3
    assert counts["sec:services"] == 3
    assert all(count == 3 for count in counts.values())


def test_entities_have_luhn_valid_isins_and_identifiers() -> None:
    fields, rows = _read_csv(REGISTRY / "entities_nifty500.csv")
    assert len(rows) >= 40
    assert "canonical_sector_id" in fields
    assert "wikidata_qid" in fields
    assert "lei" in fields
    assert "cin" in fields

    sectors = {
        sector["sector_id"]
        for sector in yaml.safe_load((REGISTRY / "sectors.yaml").read_text(encoding="utf-8"))[
            "sectors"
        ]
    }
    isins: set[str] = set()
    for row in rows:
        assert validate_isin(row["isin"]) == row["isin"]
        isins.add(row["isin"])
        assert row["canonical_sector_id"] in sectors
        assert re.fullmatch(r"Q\d+", row["wikidata_qid"])
        assert re.fullmatch(r"[A-Z0-9]{20}", row["lei"])
        assert re.fullmatch(r"^[A-Z0-9&-]{1,20}$", row["nse_symbol"])
        assert not row["cin"] or CIN_RE.fullmatch(row["cin"])
    assert len(isins) == len(rows)


def test_hsn_mappings_cover_25_verified_rows() -> None:
    paths = sorted((REGISTRY / "hsn_to_entity").glob("*.yaml"))
    assert {path.name for path in paths} == {"chemicals.yaml", "pharma.yaml"}
    rows: list[dict[str, Any]] = []
    for path in paths:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert data["review_status"] == "human_verified"
        rows.extend(data["mappings"])
    assert len(rows) == 25
    keys = set()
    for row in rows:
        assert row["review_status"] == "human_verified"
        assert row["exposure_role"] in {
            "manufacturer",
            "exporter",
            "importer",
            "import_competitive",
            "import_competing",
            "user_industry",
            "proxy",
        }
        assert row["confidence_tier"] in {"high", "medium", "low"}
        assert HSN_RE.fullmatch(row["hsn_code"])
        assert row["evidence_url"].startswith("https://")
        assert len(row["evidence_note"]) >= 10
        key = (row["entity_id"], row["hs_taxonomy"], row["hsn_code"], row["exposure_role"])
        assert key not in keys
        keys.add(key)


def test_concordance_records_2026_transitions() -> None:
    _, rows = _read_csv(REGISTRY / "hsn_concordance.csv")
    assert rows
    split_successors: dict[str, int] = {}
    for row in rows:
        assert row["from_taxonomy"] == "itc_hs_2022"
        assert row["to_taxonomy"] == "itc_hs_2026"
        assert row["effective_from"] == "2026-04-01"
        assert HSN_RE.fullmatch(row["from_hsn_code"])
        assert not row["to_hsn_code"] or HSN_RE.fullmatch(row["to_hsn_code"])
        assert row["review_status"] == "human_verified"
        if row["change_type"] == "split":
            split_successors[row["from_hsn_code"]] = (
                split_successors.get(row["from_hsn_code"], 0) + 1
            )
    assert split_successors
    assert all(count >= 2 for count in split_successors.values())


def test_audited_missing_2022_codes_have_verified_2026_successors() -> None:
    expected = {
        "28362000": {"28362010", "28362020", "28362090"},
        "29033990": {"29034900"},
        "29071100": {"29071110", "29071190"},
        "29339900": {"29339910", "29339920", "29339990"},
        "30042090": {
            "30042091",
            "30042092",
            "30042093",
            "30042094",
            "30042095",
            "30042096",
            "30042097",
            "30042099",
        },
        "30043100": {"30043110", "30043190"},
        "31021000": {"31021010", "31021090"},
        "32041700": {
            "32041711",
            "32041719",
            "32041720",
            "32041731",
            "32041739",
            "32041740",
            "32041751",
            "32041759",
            "32041761",
            "32041769",
            "32041770",
            "32041780",
            "32041790",
        },
    }

    mapped: set[str] = set()
    for path in sorted((REGISTRY / "hsn_to_entity").glob("*.yaml")):
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        mapped.update(str(item["hsn_code"]) for item in payload["mappings"])
    assert set(expected) <= mapped

    _, rows = _read_csv(REGISTRY / "hsn_concordance.csv")
    actual: dict[str, set[str]] = {}
    for row in rows:
        code = row["from_hsn_code"]
        if code not in expected:
            continue
        actual.setdefault(code, set()).add(row["to_hsn_code"])
        assert row["from_taxonomy"] == "itc_hs_2022"
        assert row["to_taxonomy"] == "itc_hs_2026"
        assert row["effective_from"] == "2026-04-01"
        assert row["review_status"] == "human_verified"
        assert row["unit_code_changed"] == "False"

    assert actual == expected


# ---------------------------------------------------------------------------
# Strict validator
# ---------------------------------------------------------------------------


def test_real_registry_is_strict_clean() -> None:
    issues = registry_validator.validate_registry(REGISTRY, strict=True)
    assert issues == []


def test_strict_validation_stays_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    def explode(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("validator attempted a network call")

    monkeypatch.setattr(registry_validator.urllib.request, "urlopen", explode)
    assert registry_validator.validate_registry(REGISTRY, strict=True) == []


def test_main_strict_exit_code(capsys: pytest.CaptureFixture[str]) -> None:
    assert registry_validator.main(["--strict", "--registry", str(REGISTRY)]) == 0
    captured = capsys.readouterr()
    assert "errors: 0" in captured.out


def test_validator_rejects_bad_isin(tmp_path: Path) -> None:
    registry = _copy_registry(tmp_path)
    path = registry / "entities_nifty500.csv"
    fields, rows = _read_csv(path)
    bad = rows[0]["isin"][:-1] + str((int(rows[0]["isin"][-1]) + 1) % 10)
    rows[0]["isin"] = bad
    _write_csv(path, fields, rows)

    issues = registry_validator.validate_registry(registry, strict=True)
    assert "ISIN_CHECKSUM" in _codes(issues)
    rendered = "\n".join(issue.render() for issue in issues)
    assert "entities_nifty500.csv:2" in rendered
    assert "isin" in rendered


def test_validator_rejects_unknown_sector_foreign_key(tmp_path: Path) -> None:
    registry = _copy_registry(tmp_path)
    path = registry / "entities_nifty500.csv"
    fields, rows = _read_csv(path)
    rows[0]["canonical_sector_id"] = "sec:not-a-real-sector"
    _write_csv(path, fields, rows)

    issues = registry_validator.validate_registry(registry, strict=True)
    foreign_key = [issue for issue in issues if issue.code == "FK_SECTOR_MISSING"]
    assert foreign_key
    assert foreign_key[0].field == "canonical_sector_id"


def test_validator_rejects_unpadded_hsn(tmp_path: Path) -> None:
    registry = _copy_registry(tmp_path)
    path = registry / "hsn_concordance.csv"
    fields, rows = _read_csv(path)
    rows[0]["from_hsn_code"] = "541"
    _write_csv(path, fields, rows)

    issues = registry_validator.validate_registry(registry, strict=True)
    hsn_issues = [issue for issue in issues if issue.code == "HSN_NOT_PADDED"]
    assert hsn_issues
    assert "00000541" in hsn_issues[0].message


def test_validator_rejects_duplicate_entity_values(tmp_path: Path) -> None:
    registry = _copy_registry(tmp_path)
    path = registry / "entities_nifty500.csv"
    fields, rows = _read_csv(path)
    rows[1]["isin"] = rows[0]["isin"]
    _write_csv(path, fields, rows)

    issues = registry_validator.validate_registry(registry, strict=True)
    duplicates = [issue for issue in issues if issue.code == "DUPLICATE_VALUE"]
    assert any(issue.field == "isin" for issue in duplicates)


def test_validator_rejects_duplicate_mapping_key(tmp_path: Path) -> None:
    registry = _copy_registry(tmp_path)
    path = registry / "hsn_to_entity" / "chemicals.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["mappings"].append(dict(data["mappings"][0]))
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")

    issues = registry_validator.validate_registry(registry, strict=True)
    assert "DUPLICATE_KEY" in _codes(issues)


def test_strict_rejects_ai_draft_but_advisory_allows_it(tmp_path: Path) -> None:
    registry = _copy_registry(tmp_path)
    path = registry / "hsn_to_entity" / "drafts" / "cipla-test.yaml"
    path.parent.mkdir(parents=True)
    path.write_text(
        yaml.safe_dump(
            {
                "review_status": "ai_draft_needs_human_review",
                "mappings": [
                    _candidate()
                    | {
                        "review_status": "ai_draft_needs_human_review",
                        "evidence_note": "Annual report p. 142: " + QUOTE,
                    }
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    strict_issues = registry_validator.validate_registry(registry, strict=True)
    assert "REVIEW_NOT_HUMAN_VERIFIED" in _codes(strict_issues)

    advisory = registry_validator.validate_registry(registry, strict=False)
    assert [issue for issue in advisory if issue.severity == "error"] == []


def test_strict_requires_license_file(tmp_path: Path) -> None:
    registry = _copy_registry(tmp_path)
    (registry / "LICENSE-DATA").unlink()
    issues = registry_validator.validate_registry(registry, strict=True)
    assert "FILE_MISSING" in _codes(issues)


def test_check_urls_uses_injected_probe_without_network() -> None:
    issues = registry_validator.validate_registry(
        REGISTRY,
        strict=True,
        check_urls=True,
        url_probe=lambda url: "blocked" if "gleif" in url else None,
    )
    unreachable = [issue for issue in issues if issue.code == "URL_UNREACHABLE"]
    assert unreachable
    assert all("gleif" in issue.message for issue in unreachable)


def test_check_urls_treats_local_certificate_failure_as_warning() -> None:
    issues = registry_validator.validate_registry(
        REGISTRY,
        strict=True,
        check_urls=True,
        url_probe=lambda url: "CERTIFICATE_VERIFY_FAILED" if "gleif" in url else None,
    )
    cert_issues = [
        issue
        for issue in issues
        if issue.code == "URL_UNREACHABLE" and "CERTIFICATE_VERIFY_FAILED" in issue.message
    ]
    assert cert_issues
    assert all(issue.severity == "warning" for issue in cert_issues)
    assert _errors(issues) == []


def test_probe_url_treats_bot_protection_as_reachable(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*_args: object, **_kwargs: object) -> object:
        raise urllib.error.HTTPError("https://example.com", 403, "Forbidden", {}, None)

    monkeypatch.setattr(registry_validator.urllib.request, "urlopen", forbidden)
    assert registry_validator.probe_url("https://example.com") is None

    def missing(*_args: object, **_kwargs: object) -> object:
        raise urllib.error.HTTPError("https://example.com", 404, "Not Found", {}, None)

    monkeypatch.setattr(registry_validator.urllib.request, "urlopen", missing)
    assert registry_validator.probe_url("https://example.com") == "HTTP 404"


# ---------------------------------------------------------------------------
# Offline AI drafter
# ---------------------------------------------------------------------------


def test_draft_candidates_with_mock_client() -> None:
    client = FakeClient({"mappings": [_candidate()]})
    result = draft.draft_candidates(REPORT_TEXT, entity_id="ent:cipla", client=client)
    assert isinstance(result, draft.DraftResponse)
    assert len(result.mappings) == 1
    assert result.mappings[0].hsn_code == "30043990"
    call = client.models.calls[0]
    assert call["model"] == draft.DEFAULT_MODEL
    config = call["config"]
    schema = config["response_schema"] if isinstance(config, dict) else config.response_schema
    assert schema is draft.DraftResponse


def test_draft_requires_page_reference_and_long_quote() -> None:
    with pytest.raises(ValueError):
        draft.DraftedMapping.model_validate(_candidate(annual_report_page="somewhere"))
    with pytest.raises(ValueError):
        draft.DraftedMapping.model_validate(_candidate(evidence_quote="too short"))


def test_draft_rejects_hallucinated_quote() -> None:
    fabricated = "This sentence is not in the report text and should never be accepted."
    client = FakeClient({"mappings": [_candidate(evidence_quote=fabricated)]})
    with pytest.raises(draft.DraftValidationError):
        draft.draft_candidates(REPORT_TEXT, entity_id="ent:cipla", client=client)


def test_draft_rejects_wrong_entity() -> None:
    client = FakeClient({"mappings": [_candidate(entity_id="ent:other-company")]})
    with pytest.raises(draft.DraftValidationError):
        draft.draft_candidates(REPORT_TEXT, entity_id="ent:cipla", client=client)


def test_draft_yaml_is_deterministic_and_tagged() -> None:
    result = draft.DraftResponse.model_validate({"mappings": [_candidate()]})
    first = draft.render_draft_yaml(
        result, source_report="annual_report_fy2025.txt", model="test-model"
    )
    second = draft.render_draft_yaml(
        result, source_report="annual_report_fy2025.txt", model="test-model"
    )
    assert first == second
    document = yaml.safe_load(first)
    assert document["review_status"] == "ai_draft_needs_human_review"
    assert document["generated_by"] == "scripts/ai_draft_pr.py"
    assert document["source_report"] == "annual_report_fy2025.txt"
    assert document["mappings"][0]["review_status"] == "ai_draft_needs_human_review"
    assert document["mappings"][0]["evidence_quote"] == QUOTE


def test_write_draft_stays_under_registry_and_validates(tmp_path: Path) -> None:
    registry = _copy_registry(tmp_path)
    result = draft.DraftResponse.model_validate({"mappings": [_candidate()]})
    target = draft.default_draft_path(registry, "ent:cipla", "annual_report_fy2025.txt")
    written = draft.write_draft_yaml(
        result,
        target=target,
        source_report="annual_report_fy2025.txt",
        model="test-model",
        registry_dir=registry,
    )
    assert written.is_file()
    assert written.parent == registry / "hsn_to_entity" / "drafts"

    advisory = registry_validator.validate_registry(registry, strict=False)
    assert [issue for issue in advisory if issue.severity == "error"] == []
    strict_issues = registry_validator.validate_registry(registry, strict=True)
    assert "REVIEW_NOT_HUMAN_VERIFIED" in _codes(strict_issues)

    with pytest.raises(FileExistsError):
        draft.write_draft_yaml(
            result,
            target=target,
            source_report="annual_report_fy2025.txt",
            model="test-model",
            registry_dir=registry,
        )


def test_write_draft_refuses_path_outside_registry(tmp_path: Path) -> None:
    result = draft.DraftResponse.model_validate({"mappings": [_candidate()]})
    with pytest.raises(draft.DraftValidationError):
        draft.write_draft_yaml(
            result,
            target=tmp_path / "outside.yaml",
            source_report="annual_report_fy2025.txt",
            model="test-model",
            registry_dir=tmp_path / "registry",
        )


def test_write_draft_refuses_to_overwrite_verified_row(tmp_path: Path) -> None:
    registry = _copy_registry(tmp_path)
    target = registry / "hsn_to_entity" / "drafts" / "verified.yaml"
    target.parent.mkdir(parents=True)
    target.write_text("review_status: human_verified\nmappings: []\n", encoding="utf-8")
    result = draft.DraftResponse.model_validate({"mappings": [_candidate()]})
    with pytest.raises(draft.DraftValidationError):
        draft.write_draft_yaml(
            result,
            target=target,
            source_report="annual_report_fy2025.txt",
            model="test-model",
            force=True,
            registry_dir=registry,
        )


def test_candidates_from_json_fixture(tmp_path: Path) -> None:
    fixture = tmp_path / "response.json"
    fixture.write_text(json.dumps({"mappings": [_candidate()]}), encoding="utf-8")
    result = draft.candidates_from_fixture(fixture)
    assert result.mappings[0].entity_id == "ent:cipla"


def test_main_dry_run_uses_offline_fixture(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    report = tmp_path / "annual_report_fy2025.txt"
    report.write_text(REPORT_TEXT, encoding="utf-8")
    fixture = tmp_path / "response.json"
    fixture.write_text(json.dumps({"mappings": [_candidate()]}), encoding="utf-8")
    registry = _copy_registry(tmp_path)

    assert (
        draft.main(
            [
                "--report",
                str(report),
                "--entity-id",
                "ent:cipla",
                "--registry",
                str(registry),
                "--offline-fixture",
                str(fixture),
                "--dry-run",
            ]
        )
        == 0
    )
    assert "ai_draft_needs_human_review" in capsys.readouterr().out
    assert not list((registry / "hsn_to_entity" / "drafts").glob("*.yaml"))


def test_build_client_without_key_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(draft.DraftConfigError):
        draft.build_client()


def test_default_draft_path_is_slugged(tmp_path: Path) -> None:
    path = draft.default_draft_path(tmp_path, "ent:dr-reddys-laboratories", "AR FY2025!.pdf")
    assert path == tmp_path / "hsn_to_entity/drafts/dr-reddys-laboratories-ar-fy2025.yaml"


def test_compute_isin_check_digit_matches_seed_data() -> None:
    _, rows = _read_csv(REGISTRY / "entities_nifty500.csv")
    for row in rows:
        assert compute_isin_check_digit(row["isin"][:11]) == row["isin"][11]


def test_no_ai_draft_rows_in_verified_registry() -> None:
    for path in (REGISTRY / "hsn_to_entity").glob("*.yaml"):
        assert "ai_draft_needs_human_review" not in path.read_text(encoding="utf-8")


def test_issue_draft_rejects_path_escaping_entity_ids(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import importlib.util

    script = REPO_ROOT / ".github" / "scripts" / "issue_to_registry_draft.py"
    spec = importlib.util.spec_from_file_location("issue_to_registry_draft", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    _, entities = _read_csv(REGISTRY / "entities_nifty500.csv")
    valid_isin = entities[0]["isin"]
    repo = tmp_path / "repo"
    registry = repo / "registry"
    registry.mkdir(parents=True)
    (registry / "hsn_to_entity").mkdir()
    _write_csv(
        registry / "entities_nifty500.csv",
        ["isin", "entity_id", "legal_name", "display_name"],
        [
            {
                "isin": valid_isin,
                "entity_id": "ent:../../escape",
                "legal_name": "Escape Co",
                "display_name": "Escape Co",
            }
        ],
    )
    body = "\n".join(
        [
            "### Company legal name",
            "Escape Co",
            "### ISIN",
            valid_isin,
            "### HSN code (8 digits)",
            "30049099",
            "### HS taxonomy",
            "itc_hs_2022",
            "### Exposure role",
            "manufacturer",
            "### Confidence tier",
            "high",
            "### Evidence URL",
            "https://example.com/evidence",
            "### Evidence note",
            "A public filing describes the exact product and exposure role.",
        ]
    )
    event_path = tmp_path / "event.json"
    event_path.write_text(
        json.dumps(
            {
                "issue": {
                    "body": body,
                    "title": "Escape attempt",
                    "html_url": "https://github.com/example/repo/issues/1",
                }
            }
        ),
        encoding="utf-8",
    )

    assert (
        module.main(
            [
                "--event-path",
                str(event_path),
                "--issue-number",
                "1",
                "--repo-root",
                str(repo),
                "--out-dir",
                str(registry / "hsn_to_entity" / "drafts"),
            ]
        )
        == 0
    )
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] is False
    assert "entity_id" in result["reason"]
    assert not (tmp_path / "escape-1-30049099.yaml").exists()
    assert not (repo / "escape-1-30049099.yaml").exists()


def test_issue_to_pr_workflow_keeps_issue_data_out_of_shell() -> None:
    payload = yaml.safe_load(
        (REPO_ROOT / ".github" / "workflows" / "issue-to-pr.yml").read_text(encoding="utf-8")
    )
    steps = payload["jobs"]["draft"]["steps"]
    runs = [step["run"] for step in steps if isinstance(step.get("run"), str)]
    assert runs
    assert all("${{ github.event.issue." not in run for run in runs)

    draft_step = next(step for step in steps if step.get("name") == "Build draft YAML")
    assert '--event-path "$GITHUB_EVENT_PATH"' in draft_step["run"]
    assert '--issue-number "$ISSUE_NUMBER"' in draft_step["run"]
