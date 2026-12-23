"""Tests for the files the web app serves: vendored fonts and nothing loaded from the network.

Covers: NFR1, NFR2
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest
from fakes import FakeChatModel
from fastapi.testclient import TestClient

from fehlerheft import config, web
from fehlerheft.store import Store
from fehlerheft.web import app as web_app

# region Test helpers

PORT = 8765
WEB = Path(web_app.__file__).parent
FONT_FILES = (
    "inter-latin-wght-normal.woff2",
    "inter-LICENSE",
    "space-grotesk-latin-wght-normal.woff2",
    "space-grotesk-LICENSE",
)
# An absolute URL other than loopback, or a protocol-relative one inside a quote, bracket or attribute.
EXTERNAL_URL = re.compile(r"https?://(?!127\.0\.0\.1|localhost)[\w.-]+|(?<=[\"'(=])//[\w-]+\.[\w.-]+")


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    app = web.create_app(config.Settings(port=PORT), Store(tmp_path / "test.db"), FakeChatModel())
    return TestClient(app, base_url=f"http://127.0.0.1:{PORT}")


# endregion

# region Fonts


@pytest.mark.parametrize("name", FONT_FILES)
def test_vendored_font_file_matches_recorded_sha256(name: str) -> None:
    digest = hashlib.sha256((WEB / "static" / "fonts" / name).read_bytes()).hexdigest()

    assert digest in (WEB / "static" / "README.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("name", [f for f in FONT_FILES if f.endswith(".woff2")])
def test_font_is_served_as_woff2(client: TestClient, name: str) -> None:
    response = client.get(f"/static/fonts/{name}")

    assert (response.status_code, response.headers["content-type"]) == (200, "font/woff2")
    assert response.content.startswith(b"wOF2")


# endregion

# region No external URLs


def test_templates_styles_and_scripts_name_no_external_url() -> None:
    files = [*WEB.glob("templates/*.html"), *WEB.glob("static/*.css"), *WEB.glob("static/*.js")]
    assert files

    found = {f.name: hits for f in files if (hits := EXTERNAL_URL.findall(f.read_text(encoding="utf-8")))}

    assert found == {}


@pytest.mark.parametrize("text", ['src="https://cdn.example.com/x.js"', "url(//fonts.example.com/a.woff2)"])
def test_external_url_pattern_finds_network_loads(text: str) -> None:
    assert EXTERNAL_URL.search(text)


# endregion
