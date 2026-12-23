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
# A URL that loads from anywhere but loopback: with a scheme, or protocol-relative after a quote, backtick, bracket,
# equals sign or the comma of a srcset.
_LOOPBACK = r"(?:127\.0\.0\.1|localhost)(?![\w@-]|\.[\w-]|:[^/\s\"'`]*@)"
EXTERNAL_URL = re.compile(
    rf"(?:https?|wss?|ftp)://(?!{_LOOPBACK})[\w\[.-]+|(?<=[\"'`(=,])\s*//(?!{_LOOPBACK})[\w-]+\.[\w.-]+", re.IGNORECASE
)


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    app = web.create_app(config.Settings(port=PORT), Store(tmp_path / "test.db"), FakeChatModel())
    return TestClient(app, base_url=f"http://127.0.0.1:{PORT}")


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
# Colour written out: a hex value, a colour function or a common colour name (transparent and currentColor are fine).
HARD_CODED_COLOUR = re.compile(
    r"#[0-9a-f]{3,8}\b|\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch)\(|"
    r"(?<![\w-])(?:white|black|red|green|blue|orange|yellow|purple|pink|brown|gr[ae]y|silver)(?![\w-])",
    re.IGNORECASE,
)


def _used_pairs() -> set[tuple[str, str]]:
    """Text and background token pairs: the ones inherited from a container, and every rule that sets both."""
    pairs = {(text, background) for text in ("text", "text-2", "text-3") for background in SURFACES}
    pairs |= {(text, background) for text in ("accent-text", "warn-text") for background in SURFACES}
    pairs.add(("warn-text", "warn-soft"))
    for body in re.findall(r"\{([^{}]*)\}", _css()):
        text = re.search(r"(?<![\w-])color:\s*var\(--([\w-]+)\)", body)
        background = re.search(r"(?<![\w-])background(?:-color)?:\s*var\(--([\w-]+)\)", body)
        if text and background:
            pairs.add((text[1], background[1]))
    return pairs


def _rules_outside_tokens() -> list[tuple[str, str]]:
    """Every rule that does not define tokens, as ``(selector, body)``."""
    return [
        (selector.strip(), body)
        for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", _css())
        if not re.match(r"\s*(?:color-scheme:[^;]*;\s*)?--", body)
    ]


def _luminance(colour: str) -> float:
    channels = (int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5))
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(first: str, second: str) -> float:
    low, high = sorted((_luminance(first), _luminance(second)))
    return (high + 0.05) / (low + 0.05)


# endregion

# region Fonts


@pytest.mark.parametrize("name", FONT_FILES)
def test_vendored_font_file_matches_its_recorded_sha256(name: str) -> None:
    digest = hashlib.sha256((WEB / "static" / "fonts" / name).read_bytes()).hexdigest()
    readme = (WEB / "static" / "README.md").read_text(encoding="utf-8")

    assert f"| `fonts/{name}` | `{digest}` |" in readme


def test_every_url_in_stylesheet_is_served(client: TestClient) -> None:
    paths = re.findall(r"url\(\s*[\"']?([^\"')]+)", _css())

    assert paths
    for path in paths:
        assert client.get(f"/static/{path}").status_code == 200, path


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


@pytest.mark.parametrize(
    "text",
    [
        'src="https://cdn.example.com/x.js"',
        "url(//fonts.example.com/a.woff2)",
        "url( //fonts.example.com/a.woff2)",
        "https://localhost.evil.com/x",
        "https://127.0.0.1.evil.com/x",
        "http://localhost@evil.com/x",
        "http://127.0.0.1:80@evil.com/x",
        "HTTPS://CDN.EXAMPLE.COM/x.js",
        "new WebSocket('wss://evil.example.com')",
        "fetch(`//evil.example.com/x`)",
        'srcset="a.png 1x, //cdn.example.com/b.png 2x"',
    ],
)
def test_external_url_pattern_finds_network_loads(text: str) -> None:
    assert EXTERNAL_URL.search(text)


@pytest.mark.parametrize(
    "text",
    [
        "Open Fehlerheft at http://127.0.0.1 and type.",
        "Open it at http://127.0.0.1.",
        'href="http://localhost:8765/patterns"',
        "ws://127.0.0.1:8765",
        "var x = 1; // a comment, e.g. this one",
    ],
)
def test_external_url_pattern_allows_loopback_and_comments(text: str) -> None:
    assert not EXTERNAL_URL.search(text)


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


def test_stylesheet_placeholder_uses_text_token() -> None:
    # The browser's default grey is not a token, so the contrast test above cannot see it.
    rules = re.findall(r"::placeholder\s*\{([^}]*)\}", _css())

    assert [re.sub(r"\s+", " ", rule).strip() for rule in rules] == ["color: var(--text-3); opacity: 1;"]
    assert ("text-3", "surface-2") in _used_pairs()


@pytest.mark.parametrize("theme", THEMES)
def test_tokens_switch_boundary_meets_contrast_of_3(theme: str) -> None:
    # Off and on, the switch must stand out from what it sits on (non-text contrast).
    tokens = _tokens(THEMES[theme])

    low = {
        f"{switch} on {background}": round(ratio, 2)
        for switch in ("switch-off", "accent")
        for background in ("ground", "surface", "surface-2")
        if (ratio := _contrast(tokens[switch], tokens[background])) < 3
    }

    assert low == {}


def test_stylesheet_has_no_colour_outside_tokens() -> None:
    found = {selector: hits for selector, body in _rules_outside_tokens() if (hits := HARD_CODED_COLOUR.findall(body))}

    assert found == {}


@pytest.mark.parametrize("value", ["#fff", "rgb(0 0 0)", "1px solid white"])
def test_hard_coded_colour_pattern_finds_written_colours(value: str) -> None:
    assert HARD_CODED_COLOUR.search(value)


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
