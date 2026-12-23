"""Tests for the shell every page shares: sidebar, to-review badge, icons and the pattern example.

Covers: FR3, FR3.2, FR4, FR9, NFR7
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fakes import FakeChatModel
from fastapi.testclient import TestClient

from fehlerheft import config, web
from fehlerheft.store import NewPattern, ProposedMistake, ReviewResult, Store
from fehlerheft.web import app as web_app

# region Test helpers

PORT = 8765
LOCAL = f"http://127.0.0.1:{PORT}"
TEMPLATES = Path(web_app.__file__).parent / "templates"


@dataclass
class Rig:
    client: TestClient
    store: Store

    def template(self, name: str) -> Any:
        return self.client.app.state.templates.env.get_template(name).module  # type: ignore[attr-defined]


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    store = Store(tmp_path / "test.db")
    app = web.create_app(config.Settings(port=PORT), store, FakeChatModel())
    return Rig(TestClient(app, base_url=LOCAL, raise_server_exceptions=False), store)


def _ended(store: Store) -> int:
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    store.end_session(session.id)
    return session.id


def _reviewed_with_proposed_mistake(store: Store) -> int:
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    turn = store.add_turn(session.id, role="learner", text="Ich habe gegangen.")
    store.end_session(session.id)
    store.set_session_status(session.id, "reviewing", expected="ended")
    mistake = ProposedMistake(turn.id, "habe", "bin", "Ich bin gegangen.", "perfekt_auxiliary", "p", "sein", 0.9)
    pattern = NewPattern("p", "perfekt_auxiliary", "sein", "Ich bin gegangen.")
    store.record_review(session.id, ReviewResult(mistakes=[mistake], new_patterns=[pattern]))
    return session.id


def _badge(page: str) -> int | None:
    found = re.search(r'nav-badge">(\d+)<', page)
    return int(found[1]) if found else None


# endregion

# region Sidebar


@pytest.mark.parametrize("path", ["/", "/patterns"])
def test_sidebar_on_page_has_navigation_theme_switch_and_privacy_note(rig: Rig, path: str) -> None:
    page = rig.client.get(path).text

    assert 'id="shell"' in page
    assert f'href="{LOCAL}/patterns"' in page
    assert "data-theme-toggle" in page
    assert "Runs on this computer" in page
    current = re.findall(r'href="([^"]+)" aria-current="page"', page)
    assert current == [f"{LOCAL}{path}"]


def test_shell_holds_flash_and_main(rig: Rig) -> None:
    page = rig.client.get("/").text

    assert page.index('id="shell"') < page.index('id="flash"') < page.index("<main>")


def test_sidebar_left_out_of_conversation_page(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    session = rig.store.start_session(level="A2", scenario_key=None, live_model="m")
    monkeypatch.setattr(rig.store, "session_counts", lambda: pytest.fail("no sidebar, so no badge query"))

    response = rig.client.get(f"/sessions/{session.id}")

    assert response.status_code == 200
    assert 'class="sidebar"' not in response.text
    assert "data-theme-toggle" in response.text
    assert f'href="{LOCAL}/"' in response.text


# endregion

# region Badge


def test_badge_absent_with_nothing_to_review(rig: Rig) -> None:
    rig.store.start_session(level="A2", scenario_key=None, live_model="m")  # active: not to review

    assert _badge(rig.client.get("/").text) is None


def test_badge_counts_sessions_to_review_on_every_page(rig: Rig) -> None:
    _ended(rig.store)
    failed = _ended(rig.store)
    rig.store.set_session_status(failed, "reviewing", expected="ended")
    rig.store.set_session_status(failed, "review_failed", expected="reviewing", error="boom")
    undecided = _reviewed_with_proposed_mistake(rig.store)
    done = _ended(rig.store)
    rig.store.set_session_status(done, "reviewing", expected="ended")
    rig.store.record_review(done, ReviewResult())

    for path in ("/", "/patterns", f"/sessions/{undecided}/review"):
        assert _badge(rig.client.get(path).text) == 3, path


def test_badge_drops_after_last_decision(rig: Rig) -> None:
    session_id = _reviewed_with_proposed_mistake(rig.store)
    (mistake,) = rig.store.list_mistakes(session_id)

    rig.store.set_mistake_status(mistake.id, "rejected")

    assert _badge(rig.client.get("/").text) is None


def test_error_page_has_sidebar_without_badge_or_store_query(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    _ended(rig.store)
    monkeypatch.setattr(rig.store, "session_counts", lambda: pytest.fail("an error page must not query the store"))

    response = rig.client.get("/nope")

    assert response.status_code == 404
    assert 'class="sidebar"' in response.text
    assert _badge(response.text) is None


# endregion

# region Partials


def test_icons_every_name_draws_a_hidden_svg(rig: Rig) -> None:
    icons = rig.template("_icons.html")

    assert icons.PATHS
    for name in icons.PATHS:
        svg = str(icons.icon(name))
        assert 'aria-hidden="true"' in svg
        assert re.search(r"<(path|circle|rect) ", svg), name


def test_icons_used_in_templates_all_exist(rig: Rig) -> None:
    used = {n for f in TEMPLATES.glob("*.html") for n in re.findall(r"icon\('([\w-]+)'", f.read_text(encoding="utf-8"))}

    assert used <= set(rig.template("_icons.html").PATHS)


@pytest.mark.parametrize(
    ("stacked", "css_class"), [(False, 'class="example"'), (True, 'class="example example-stacked"')]
)
def test_pattern_example_strikes_original_and_escapes(rig: Rig, stacked: bool, css_class: str) -> None:
    html = str(rig.template("_pattern_example.html").pattern_example("mit <mein>", "mit meinem", stacked))

    assert css_class in html
    assert '<del class="example-original" lang="de">mit &lt;mein&gt;</del>' in html
    assert '<ins class="example-corrected" lang="de">mit meinem</ins>' in html


# endregion
