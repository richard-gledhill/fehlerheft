"""Tests for the Settings screen: the settings in use, their origin and the models' status.

Covers: FR7, FR7.1, FR9
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from fakes import FakeChatModel, FakeSynthesizer
from fastapi import FastAPI
from fastapi.testclient import TestClient

from fehlerheft import config, web
from fehlerheft.store import Store
from fehlerheft.web.settings_page import NOT_SHOWN

# region Test helpers

LOCAL = "http://127.0.0.1:8765"
LIVE, REVIEW = "gemma4:12b", "other"
Handler = Callable[[httpx.Request], httpx.Response]


@dataclass
class Rig:
    app: FastAPI
    client: TestClient
    asked: list[str]

    def page(self, path: str = "/settings") -> str:
        response = self.client.get(path)
        assert response.status_code == 200
        return html.unescape(response.text)


def _ollama(pulled: list[str], loaded: dict[str, int] | None = None) -> Handler:
    """An Ollama that has ``pulled`` and holds ``loaded`` (name to GPU bytes); without it ``/api/ps`` fails."""

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": name} for name in pulled]})
        if loaded is None:
            return httpx.Response(500)
        models = [{"name": name, "size": size, "size_vram": size} for name, size in loaded.items()]
        return httpx.Response(200, json={"models": models})

    return handle


def _down(request: httpx.Request) -> httpx.Response:
    msg = "refused"
    raise httpx.ConnectError(msg)


def _rig(tmp_path: Path, toml: str = "", ollama: Handler = _down, *, voice: bool = True) -> Rig:
    folder = tmp_path / "config"
    folder.mkdir()
    if toml:
        (folder / "config.toml").write_text(toml, encoding="utf-8")
    settings = config.load_settings(folder)
    settings.voice_dir = tmp_path / "voices"
    store = Store(tmp_path / "data" / "test.db")
    app = web.create_app(settings, store, FakeChatModel(), synthesizer=FakeSynthesizer() if voice else None)
    asked: list[str] = []

    def record(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return ollama(request)

    app.state.status_client = lambda: httpx.Client(transport=httpx.MockTransport(record))
    app.state.clock = lambda: datetime(2026, 12, 27, 9, 30, 5, tzinfo=UTC)
    app.state.timezone = UTC
    return Rig(app, TestClient(app, base_url=LOCAL), asked)


def _line(page: str, key: str) -> str:
    """The text of the line that shows the setting ``key``."""
    found = re.search(rf"<code>{key}</code></dt>(.*?)</dd>", page, re.DOTALL)
    assert found is not None, key
    return " ".join(re.sub(r"<[^>]+>", " ", found[1]).split())


@pytest.fixture(autouse=True)
def _isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FEHLERHEFT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("FEHLERHEFT_CACHE_DIR", str(tmp_path / "cache"))


# endregion

# region GET /settings


def test_show_settings_every_setting_on_page(tmp_path: Path) -> None:
    page = _rig(tmp_path).page()

    for name in config.Settings.model_fields.keys() - NOT_SHOWN:
        assert _line(page, name)


def test_show_settings_value_with_origin(tmp_path: Path) -> None:
    toml = 'live_model = "a"\nreview_model = "b"\nlive_keep_alive = -1\nthink = true\ntts_command = ["x y", "z"]\n'

    page = _rig(tmp_path, toml).page()

    assert _line(page, "live_model") == "a config.toml"
    assert _line(page, "review_model") == "b config.toml"
    assert _line(page, "live_keep_alive") == "always config.toml"
    assert _line(page, "think") == "on config.toml"
    assert _line(page, "tts_command") == '"x y" z config.toml'
    assert _line(page, "recency_half_life_days") == "14 days default"
    assert _line(page, "data_dir").endswith("environment")


def test_show_settings_keep_alive_in_seconds(tmp_path: Path) -> None:
    assert _line(_rig(tmp_path, "live_keep_alive = 90\n").page(), "live_keep_alive") == "90 seconds config.toml"


def test_show_settings_same_model_for_both_roles_says_so(tmp_path: Path) -> None:
    page = _rig(tmp_path).page()

    assert "The same model as the conversation." in _line(page, "review_model")


def test_show_settings_never_waits_for_ollama(tmp_path: Path) -> None:
    rig = _rig(tmp_path)

    page = rig.page()

    assert rig.asked == []
    assert f'hx-get="{LOCAL}/settings/status" hx-trigger="load"' in page
    assert "/settings?status=true" in page  # the way without JavaScript


@pytest.mark.parametrize("installed", [True, False])
def test_show_settings_voice_files(tmp_path: Path, installed: bool) -> None:
    rig = _rig(tmp_path)
    if installed:
        (tmp_path / "voices").mkdir()
        for suffix in (".onnx", ".onnx.json"):
            (tmp_path / "voices" / f"en_GB-cori-high{suffix}").write_bytes(b"x")

    line = _line(rig.page(), "english_voice")

    assert ("Installed." in line) is installed
    assert ("download_voices en_GB-cori-high" in line) is not installed


@pytest.mark.parametrize("voice", [True, False])
def test_show_settings_spoken_replies(tmp_path: Path, voice: bool) -> None:
    page = _rig(tmp_path, voice=voice).page()

    assert ("Replies are shown as text only." in page) is not voice


def test_show_settings_how_to_change(tmp_path: Path) -> None:
    rig = _rig(tmp_path)
    before = rig.page()
    (tmp_path / "config" / "config.toml").write_text("port = 9000\n", encoding="utf-8")
    after = rig.page()

    assert "fehlerheft config --init" in before
    assert "has changed since" not in before
    assert "fehlerheft config --init" not in after
    assert "has changed since" in after


# endregion

# region GET /settings/status

TWO_MODELS = f'review_model = "{REVIEW}"\n'


@pytest.mark.parametrize("path", ["/settings/status", "/settings?status=true"])
def test_settings_status_loaded_and_ready(tmp_path: Path, path: str) -> None:
    rig = _rig(tmp_path, TWO_MODELS, _ollama([LIVE, f"{REVIEW}:latest"], {LIVE: 8_140_000_000}))

    page = rig.page(path)

    assert "Loaded now, 8.1 GB in GPU memory." in page
    assert "Ready, not loaded now." in page
    assert "Checked at 09:30:05." in page
    assert ("<html" in page) is path.startswith("/settings?")


def test_settings_status_untagged_model_matches_latest(tmp_path: Path) -> None:
    rig = _rig(
        tmp_path, f'live_model = "{REVIEW}"\n{TWO_MODELS}', _ollama([f"{REVIEW}:latest"], {f"{REVIEW}:latest": 1})
    )

    page = rig.page("/settings/status")

    assert page.count("<li>") == 1  # one model in both roles is listed once
    assert "Loaded now" in page


def test_settings_status_missing_model_has_pull_command(tmp_path: Path) -> None:
    page = _rig(tmp_path, TWO_MODELS, _ollama([LIVE], {})).page("/settings/status")

    assert "Not downloaded." in page
    assert f"ollama pull {REVIEW}" in page


def test_settings_status_loaded_list_fails_still_ready(tmp_path: Path) -> None:
    page = _rig(tmp_path, ollama=_ollama([LIVE])).page("/settings/status")

    assert "Ready" in page


def test_settings_status_ollama_down(tmp_path: Path) -> None:
    page = _rig(tmp_path).page("/settings/status")

    assert "Ollama did not answer" in page
    assert "Check again" in page


# endregion
