"""Tests for the files the web app serves: vendored fonts and nothing loaded from the network.

Covers: NFR1, NFR2, NFR7, FR9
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


def _css() -> str:
    return re.sub(r"/\*.*?\*/", "", (WEB / "static" / "style.css").read_text(encoding="utf-8"), flags=re.DOTALL)


def _tokens(selector: str) -> dict[str, str]:
    """The colour tokens of the one rule with ``selector``."""
    (body,) = [
        body
        for found, body in re.findall(r"([^{}]+)\{([^{}]*)\}", _css())
        if found.strip() == selector and "--ground" in body
    ]
    return dict(re.findall(r"--([\w-]+):\s*(#[0-9A-Fa-f]{6})\b", body))


THEMES = {"light": ":root", "dark": ':root[data-theme="dark"]'}
SURFACES = ("ground", "surface", "surface-2", "fill", "fill-2", "accent-soft")


def _used_pairs() -> set[tuple[str, str]]:
    """Text and background token pairs: the ones inherited from a container, and every rule that sets both."""
    pairs = {(text, background) for text in ("text", "text-2", "text-3") for background in SURFACES}
    pairs |= {("accent-text", background) for background in ("ground", "surface", "surface-2", "accent-soft")}
    pairs |= {("warn-text", background) for background in ("ground", "surface", "surface-2", "warn-soft")}
    for body in re.findall(r"\{([^{}]*)\}", _css()):
        text = re.search(r"(?<![\w-])color:\s*var\(--([\w-]+)\)", body)
        background = re.search(r"(?<![\w-])background(?:-color)?:\s*var\(--([\w-]+)\)", body)
        if text and background:
            pairs.add((text[1], background[1]))
    return pairs


def _luminance(colour: str) -> float:
    channels = (int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5))
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(first: str, second: str) -> float:
    low, high = sorted((_luminance(first), _luminance(second)))
    return (high + 0.05) / (low + 0.05)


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

# region Theme


@pytest.mark.parametrize("theme", THEMES)
def test_tokens_text_pairs_meet_contrast_of_4_5(theme: str) -> None:
    tokens = _tokens(THEMES[theme])

    low = {
        f"{text} on {background}": round(ratio, 2)
        for text, background in sorted(_used_pairs())
        if (ratio := _contrast(tokens[text], tokens[background])) < 4.5
    }

    assert low == {}


def test_tokens_used_pairs_include_component_rules() -> None:
    assert {("on-accent", "accent"), ("surface", "text"), ("surface", "warn-text")} <= _used_pairs()


def test_tokens_dark_for_system_and_switch_are_the_same() -> None:
    assert _tokens(':root:not([data-theme="light"])') == _tokens(THEMES["dark"])
    assert _tokens(THEMES["dark"]).keys() == _tokens(THEMES["light"]).keys()


def test_contrast_of_black_on_white_is_21() -> None:
    assert round(_contrast("#000000", "#FFFFFF"), 1) == 21.0


def test_theme_head_script_runs_before_stylesheet_with_same_key(client: TestClient) -> None:
    page = client.get("/").text
    script = client.get("/static/theme.js").text

    assert page.index('localStorage.getItem("fehlerheft.theme")') < page.index('rel="stylesheet"')
    assert 'KEY = "fehlerheft.theme"' in script
    assert "/static/theme.js" in page


# endregion
