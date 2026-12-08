"""Shared offline fixtures for the TradeStat MEIDB adapter tests."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def fixture_path(name: str) -> Path:
    return FIXTURES / name


def read_fixture(name: str) -> str:
    return fixture_path(name).read_text(encoding="utf-8")


def form_page(token: str) -> str:
    return (
        "<!DOCTYPE html><html><body>"
        '<form method="POST" action="/meidb/commoditywise_export">'
        f'<input type="hidden" name="_token" value="{token}">'
        "</form></body></html>"
    )


def page_with_token(html: str, token: str) -> str:
    """Embed a CSRF token in a saved report page, like the live portal does."""
    return html.replace(
        "</body>",
        f'<input type="hidden" name="_token" value="{token}"></body>',
        1,
    )


class FakePortal:
    """Deterministic in-memory stand-in for the MEIDB portal.

    The live portal regenerates the Laravel session after every POST and
    embeds the next token in the response. The fake does the same so tests
    exercise first-try reuse rather than a rejected-token retry.
    """

    def __init__(self) -> None:
        self.get_tokens: list[str] = []
        self.post_tokens: list[str] = []
        self.issued_tokens: list[str] = []
        self.calls: list[tuple[str, str]] = []

    def _mint_token(self) -> str:
        token = f"csrf-token-{len(self.issued_tokens) + 1}"
        self.issued_tokens.append(token)
        return token

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, str(request.url)))
        if request.method == "GET":
            token = self._mint_token()
            self.get_tokens.append(token)
            return httpx.Response(
                200,
                text=form_page(token),
                headers={"content-type": "text/html; charset=utf-8"},
            )

        form = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
        self.post_tokens.append(form["_token"])
        url = str(request.url)
        is_import = "import" in url
        flow = "import" if is_import else "export"
        if "all_countries" in url:
            return httpx.Response(
                200,
                text=page_with_token(
                    read_fixture("meidb_export_2026-03-01_value_usd_mn_partner_29420090.html"),
                    self._mint_token(),
                ),
                headers={"content-type": "text/html; charset=utf-8"},
            )

        month_field = "imddMonth" if is_import else "ddMonth"
        report_field = "imddReportVal" if is_import else "ddReportVal"
        month = int(form[month_field])
        report = form[report_field]
        slug = {"1": "value_usd_mn", "2": "quantity", "3": "value_inr_cr"}[report]
        name = f"meidb_{flow}_2026-{month:02d}-01_{slug}_world.html"
        return httpx.Response(
            200,
            text=page_with_token(read_fixture(name), self._mint_token()),
            headers={"content-type": "text/html; charset=utf-8"},
        )


class RecordingSleep:
    def __init__(self) -> None:
        self.calls: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


def make_client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)


@pytest.fixture
def fake_portal() -> FakePortal:
    return FakePortal()


@pytest.fixture
def recording_sleep() -> RecordingSleep:
    return RecordingSleep()
