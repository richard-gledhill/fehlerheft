"""Tests for the visual cues beside nouns.

Covers: FR1.6
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

import pytest
from fakes import FakeChatModel
from fastapi.testclient import TestClient

from fehlerheft import config, web
from fehlerheft.languages import load_cues
from fehlerheft.store import Store
from fehlerheft.web import cues
from fehlerheft.web.cues import split_cues

# region Test helpers

LOCAL = "http://127.0.0.1:8765"
ORIGIN = {"Origin": LOCAL}
HTMX = {**ORIGIN, "HX-Request": "true"}
OPENING = "Ein Kaffee oder ein Tee?"
SAID = "Einen Kaffee, bitte."
WORDS = {"Kaffee": "☕", "Apfel": "🍎", "Äpfeln": "🍎", "Fuß": "🦶", "U-Bahn": "🚇"}


def _cue(emoji: str) -> str:
    return f'<span class="cue" aria-hidden="true">{emoji}</span>'


@dataclass
class Rig:
    client: TestClient
    model: FakeChatModel
    override_dir: Path

    def start(self, opening: str = OPENING) -> str:
        """Start a session and return its page."""
        self.model.queue(opening)
        data = {"level": "A2", "scenario": "cafe"}
        response = self.client.post("/sessions", data=data, headers=ORIGIN, follow_redirects=False)
        return self.client.get(response.headers["location"]).text

    def say(self, text: str) -> str:
        self.model.queue("Gern!")
        return self.client.post("/sessions/1/turns", data={"text": text}, headers=HTMX).text


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    settings = config.Settings(port=8765, config_dir=tmp_path / "config", data_dir=tmp_path / "data")
    model = FakeChatModel()
    app = web.create_app(settings, Store(tmp_path / "data" / "test.db"), model)
    client = TestClient(app, base_url=LOCAL, raise_server_exceptions=False)
    return Rig(client, model, settings.language_override_dir)


def _override(rig: Rig, text: str) -> None:
    rig.override_dir.mkdir(parents=True, exist_ok=True)
    (rig.override_dir / "cues.toml").write_text(text, encoding="utf-8")


# endregion

# region split_cues


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Kaffee", [("Kaffee", "☕")]),
        ("Ein Kaffee, bitte.", [("Ein Kaffee", "☕"), (", bitte.", None)]),
        ("„Kaffee“?\n  Apfel!", [("„Kaffee", "☕"), ("“?\n  Apfel", "🍎"), ("!", None)]),
        ("Mit Äpfeln zu Fuß", [("Mit Äpfeln", "🍎"), (" zu Fuß", "🦶")]),
        ("Die U-Bahn.", [("Die U-Bahn", "🚇"), (".", None)]),
        ("", []),
    ],
)
def test_split_cues_listed_word_gets_emoji(text: str, expected: list[tuple[str, str | None]]) -> None:
    pieces = split_cues(text, WORDS)

    assert pieces == expected
    assert "".join(piece for piece, _ in pieces) == text


@pytest.mark.parametrize(
    "text",
    ["kaffee", "Kaffees", "Eiskaffee", "Kaffeetasse", "Kaffee-Tasse", "Apfel- und Birnensaft", "Fuss", "Kaffee2"],
)
def test_split_cues_other_word_gets_none(text: str) -> None:
    assert split_cues(text, WORDS) == [(text, None)]


# endregion

# region cue_marker


def test_conversation_bubbles_show_cues_after_nouns(rig: Rig) -> None:
    opening = rig.start()
    conversation = rig.say(SAID)

    assert f"Ein Kaffee{_cue('☕')} oder ein Tee{_cue('🍵')}?</span>" in opening
    assert f'<span lang="de">Einen Kaffee{_cue("☕")}, bitte.</span>' in conversation
    # Without the cues the bubble holds exactly the turn's text.
    assert f'<span lang="de">{SAID}</span>' in re.sub(r'<span class="cue"[^>]*>[^<]*</span>', "", conversation)


def test_edit_field_and_heard_line_have_no_cues(rig: Rig) -> None:
    rig.start()
    conversation = rig.say(SAID)
    created = re.findall(r'name="created" value="([^"]*)"', conversation)[0]

    saved = rig.client.patch("/turns/2", data={"text": "Einen Tee.", "created": created}, headers=HTMX).text

    assert f"Einen Tee{_cue('🍵')}." in saved
    assert re.findall(r"<textarea[^>]*>(.*?)</textarea>", saved, re.S) == ["Einen Tee."]
    assert f'<p class="heard">Heard: {SAID}</p>' in saved


def test_turn_text_stays_escaped(rig: Rig) -> None:
    page = rig.start("<b>Kaffee</b>")

    assert f"&lt;b&gt;Kaffee{_cue('☕')}&lt;/b&gt;" in page


def test_override_file_replaces_packaged_cues(rig: Rig) -> None:
    _override(rig, '[[cues]]\nemoji = "🫖"\nwords = ["Tee"]\n')

    page = rig.start()

    assert f"Ein Kaffee oder ein Tee{_cue('🫖')}?" in page


def test_broken_cues_file_is_logged_and_shows_none(rig: Rig, caplog: pytest.LogCaptureFixture) -> None:
    _override(rig, "nonsense")

    with caplog.at_level(logging.ERROR, logger=cues.__name__):
        page = rig.start()

    assert OPENING in page
    assert 'class="cue"' not in page
    assert "Cannot load the visual cues" in caplog.text


def test_cue_list_is_read_once_per_response_and_only_for_turns(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    rig.start()
    rig.say(SAID)
    calls: list[str] = []

    def counting(language: str, override_dir: Path) -> object:
        calls.append(language)
        return load_cues(language, override_dir)

    monkeypatch.setattr(cues, "load_cues", counting)

    rig.client.get("/sessions/1")
    assert calls == ["de"]
    rig.client.get("/")
    assert calls == ["de"]


def test_word_pictures_switch_is_off_by_default(rig: Rig) -> None:
    page = rig.start()

    switch = page.split('id="toggle-cues"')[1].split(">")[0]
    assert "checked" not in switch
    assert page.index('id="toggle-partner-text"') < page.index("Word pictures")
    assert ".cue { display: none;" in rig.client.get("/static/style.css").text
    assert "fehlerheft.showCues" in rig.client.get("/static/ptt.js").text


def test_word_pictures_switch_stays_in_ended_session(rig: Rig) -> None:
    rig.start()

    rig.client.post("/sessions/1/end", headers=ORIGIN)
    page = rig.client.get("/sessions/1").text

    assert 'id="toggle-cues"' in page
    assert f"Ein Kaffee{_cue('☕')}" in page


# endregion
