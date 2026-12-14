import datetime
import pathlib

import pytest

pytest.importorskip("google.cloud.storage")

import main

FIXTURES = pathlib.Path(__file__).parent / "fixtures"
FRIDAY = datetime.date(2026, 10, 23)

LEGACY_HTML = """
<html><body><div class="rich-text relative">
<p><strong>Thursday, 10/22/2026 p.m.</strong></p>
<ul><li>First point</li><li>Second point</li></ul>
</div></body></html>
"""


@pytest.fixture
def json_page() -> str:
    return (FIXTURES / "ej_recap_json_2026-10-23.html").read_text(encoding="utf-8")


def test_parses_recap_from_json_script(json_page):
    result = main.parse_ej_recap(json_page, FRIDAY)
    assert result is not None
    assert result.count("<li") == 3
    assert "Stocks lower to end a volatile week" in result


def test_returns_none_when_date_does_not_match(json_page):
    assert main.parse_ej_recap(json_page, FRIDAY - datetime.timedelta(days=1)) is None


def test_legacy_markup_still_supported():
    result = main.parse_ej_recap(LEGACY_HTML, datetime.date(2026, 10, 22))
    assert result == "<li>First point</li><li>Second point</li>"


def test_returns_none_when_no_recap_present():
    assert main.parse_ej_recap("<html><body><p>nothing</p></body></html>", FRIDAY) is None


def test_ignores_malformed_json_scripts():
    html = '<script type="application/json">{not json</script>' + LEGACY_HTML
    assert main.parse_ej_recap(html, datetime.date(2026, 10, 22)) is not None


def test_retry_budget_fits_function_timeout():
    assert main.EJ_RETRY_DELAY * main.EJ_MAX_RETRIES < 540
