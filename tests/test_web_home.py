"""Tests for the Home screen: scenario list by level, banner, focus patterns and the sessions table.

Covers: FR1.2, FR1.3, FR2.2, FR3.3, FR4.1, FR7, FR9
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fakes import FakeChatModel
from fastapi.testclient import TestClient

from fehlerheft import config, languages, services, web
from fehlerheft.languages import LEVELS, load_scenarios
from fehlerheft.store import NewPattern, ProposedMistake, ReviewResult, SessionCounts, Store

# region Test helpers

PORT = 8765
LOCAL = f"http://127.0.0.1:{PORT}"
NOW = datetime(2026, 12, 20, 19, 0, tzinfo=UTC)  # a Sunday evening
UTC_PLUS_2 = timezone(timedelta(hours=2))


@dataclass
class Rig:
    client: TestClient
    store: Store

    def page(self, path: str = "/") -> str:
        response = self.client.get(path)
        assert response.status_code == 200
        return response.text


def _rig(tmp_path: Path, *, now: datetime = NOW, zone: timezone = UTC_PLUS_2) -> Rig:
    settings = config.Settings(port=PORT, config_dir=tmp_path / "config", data_dir=tmp_path / "data")
    store = Store(tmp_path / "data" / "test.db")
    app = web.create_app(settings, store, FakeChatModel())
    app.state.clock = lambda: now
    app.state.timezone = zone
    return Rig(TestClient(app, base_url=LOCAL, raise_server_exceptions=False), store)


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return _rig(tmp_path)


def _session(
    store: Store,
    status: str,
    *,
    scenario: str | None = None,
    started: datetime = NOW,
    spans: tuple[str, str] = ("habe", "bin"),
) -> int:
    """A session in ``status``; a reviewed one has one accepted mistake, ``undecided`` one proposed mistake."""
    session = store.start_session(level="A2", scenario_key=scenario, live_model="m", now=started)
    turn = store.add_turn(session.id, role="learner", text="Ich habe gegangen.", now=started)
    if status == "active":
        return session.id
    store.end_session(session.id)
    if status == "ended":
        return session.id
    store.set_session_status(session.id, "reviewing", expected="ended")
    if status == "review_failed":
        store.set_session_status(session.id, "review_failed", expected="reviewing", error="boom")
    elif status in ("reviewed", "undecided"):
        mistake = ProposedMistake(turn.id, *spans, "Ich bin gegangen.", "perfekt_auxiliary", "p", "why", 0.9)
        pattern = NewPattern("p", "perfekt_auxiliary", "Perfekt with sein", "Ich bin gegangen.")
        (stored,) = store.record_review(session.id, ReviewResult(mistakes=[mistake], new_patterns=[pattern]))
        if status == "reviewed":
            store.set_mistake_status(stored.id, "accepted")
    return session.id


def _radios(page: str, name: str) -> dict[str, str]:
    """Each radio of a group: its value and the rest of its tag."""
    return dict(re.findall(rf'<input type="radio" name="{name}" value="([^"]*)"([^>]*)>', page))


def _checked(page: str, name: str) -> list[str]:
    return [value for value, rest in _radios(page, name).items() if " checked" in rest]


def _switch(page: str, name: str) -> str:
    """The rest of a switch's tag, from its id."""
    return page.split(f'id="{name}"')[1].split(">")[0]


def _row(page: str, session_id: int) -> str:
    rows = [row for row in re.findall(r"<tr>.*?</tr>", page, re.S) if f">Session {session_id}</a>" in row]
    assert len(rows) == 1
    return rows[0]


# endregion

# region Scenario list


@pytest.mark.parametrize("level", LEVELS)
def test_scenario_list_level_offers_first_and_disables_rest(rig: Rig, level: str) -> None:
    scenarios = load_scenarios()
    offered = [s.key or "" for s in scenarios if level in s.levels]
    rest = [s.key or "" for s in scenarios if level not in s.levels]

    page = rig.page(f"/scenarios?level={level}")

    radios = _radios(page, "scenario")
    assert list(radios) == offered + rest
    assert [value for value, tag in radios.items() if "disabled" in tag] == rest
    assert f"{len(offered)} of {len(scenarios)} scenarios at {level}" in page
    assert (f"Not offered at {level}" in page) is bool(rest)
    assert "<html" not in page


@pytest.mark.parametrize(
    ("level", "wanted", "selected"),
    [("A1", "cafe", "cafe"), ("B1", "cafe", ""), ("B1", "doctor", "doctor"), ("A1", "", ""), ("A1", "gone", "")],
)
def test_scenario_list_selection_kept_or_first_offered(rig: Rig, level: str, wanted: str, selected: str) -> None:
    page = rig.page(f"/scenarios?level={level}&scenario={wanted}")

    assert _checked(page, "scenario") == [selected]


def test_scenario_list_unknown_level_refused(rig: Rig) -> None:
    assert rig.client.get("/scenarios?level=C2").status_code == 422


def test_start_page_level_query_reloads_without_javascript(rig: Rig) -> None:
    page = rig.page("/?level=B1&scenario=doctor")

    assert _checked(page, "level") == ["B1"]
    assert _checked(page, "scenario") == ["doctor"]


def test_start_page_noscript_button_follows_start(rig: Rig) -> None:
    # The first submit button is the one Enter presses.
    page = rig.page()

    button = f'<button type="submit" class="btn" name="reload" value="1" formmethod="get" formaction="{LOCAL}/">'
    assert page.index("Start speaking") < page.index(f"<noscript>\n        {button}") < page.index("</form>")
    assert 'hx-disabled-elt="find .btn-primary" autocomplete="off">' in page


@pytest.mark.parametrize("on", [True, False])
def test_start_page_level_reload_keeps_switches(rig: Rig, on: bool) -> None:
    rig.store.update_profile(recasts_enabled=not on, keep_audio=not on)
    query = "&recasts=true&keep_audio=true" if on else ""

    page = rig.page(f"/?level=B1&reload=1{query}")

    for switch in ("recasts", "keep_audio"):
        assert (" checked" in _switch(page, switch)) is on


def test_start_page_history_is_not_cached(rig: Rig) -> None:
    assert 'hx-history="false"' in rig.page()


# endregion

# region Switches


def test_switches_follow_profile(rig: Rig) -> None:
    page = rig.page()
    assert 'name="recasts" value="true" checked' in _switch(page, "recasts")
    assert " checked" not in _switch(page, "keep_audio")

    rig.store.update_profile(keep_audio=True)

    assert 'name="keep_audio" value="true" checked' in _switch(rig.page(), "keep_audio")


def test_start_page_unknown_level_uses_profile(rig: Rig) -> None:
    rig.store.update_profile(level="A1")

    assert _checked(rig.page("/?level=C2"), "level") == ["A1"]


def test_level_control_overrides_inherited_htmx_attributes(rig: Rig) -> None:
    match = re.search(r'<fieldset class="segmented"([^>]*)>', rig.page())

    assert match is not None
    for attribute in (
        f'hx-get="{LOCAL}/scenarios"',
        'hx-target="#scenario-picker"',
        'hx-select="unset"',
        'hx-swap="outerHTML"',
        'hx-sync="this:replace"',
        'hx-disabled-elt="unset"',
        'hx-trigger="change"',
        "hx-include=\"[name='level'], [name='scenario']\"",
    ):
        assert attribute in match[1]


# endregion

# region Partner voice

KERSTIN = "de_DE-kerstin-medium"
THORSTEN = "de_DE-thorsten-high"


def _voice_rig(tmp_path: Path, *installed: str, piper: str | None = "1.9.2", tts_voice: str = THORSTEN) -> Rig:
    (tmp_path / "data" / "voices").mkdir(parents=True, exist_ok=True)
    for name in installed:
        for suffix in (".onnx", ".onnx.json"):
            (tmp_path / "data" / "voices" / f"{name}{suffix}").write_bytes(b"x")
    settings = config.Settings(
        port=PORT, config_dir=tmp_path / "config", data_dir=tmp_path / "data", tts_voice=tts_voice
    )
    store = Store(tmp_path / "data" / "test.db")
    app = web.create_app(settings, store, FakeChatModel())
    app.state.piper_version = lambda: piper
    return Rig(TestClient(app, base_url=LOCAL, raise_server_exceptions=False), store)


def test_voice_one_installed_shows_no_choice_but_how_to_add(tmp_path: Path) -> None:
    page = _voice_rig(tmp_path, THORSTEN).page()

    assert _radios(page, "voice") == {}
    assert "Partner voice: Thorsten (male)" in page
    assert "Add another voice" in page
    assert f"piper_tts.download_voices {KERSTIN}" in page
    assert f"piper_tts.download_voices {THORSTEN}" not in page
    assert "needs Piper" not in page


def test_voice_two_installed_offers_both_and_selects_stored(tmp_path: Path) -> None:
    rig = _voice_rig(tmp_path, THORSTEN, KERSTIN)
    page = rig.page()

    assert list(_radios(page, "voice")) == [THORSTEN, KERSTIN]
    assert _checked(page, "voice") == [THORSTEN]
    assert "Thorsten (male)" in page
    assert "Kerstin (female)" in page
    assert "Add another voice" not in page

    rig.store.set_voice(KERSTIN)

    assert _checked(rig.page(), "voice") == [KERSTIN]


def test_voice_model_without_config_is_not_offered(tmp_path: Path) -> None:
    rig = _voice_rig(tmp_path, THORSTEN)
    (tmp_path / "data" / "voices" / f"{KERSTIN}.onnx").write_bytes(b"x")

    assert _radios(rig.page(), "voice") == {}


def test_voice_stored_but_uninstalled_shows_tts_voice(tmp_path: Path) -> None:
    rig = _voice_rig(tmp_path, THORSTEN)
    rig.store.set_voice(KERSTIN)

    assert "Partner voice: Thorsten (male)" in rig.page()


def test_voice_tts_voice_outside_list_is_shown_by_name(tmp_path: Path) -> None:
    rig = _voice_rig(tmp_path, KERSTIN, "de_DE-mine-low", tts_voice="de_DE-mine-low")
    page = rig.page()

    assert list(_radios(page, "voice")) == ["de_DE-mine-low", KERSTIN]
    assert _checked(page, "voice") == ["de_DE-mine-low"]
    assert "<span>de_DE-mine-low</span>" in page


def test_voice_level_reload_keeps_selection(tmp_path: Path) -> None:
    rig = _voice_rig(tmp_path, THORSTEN, KERSTIN)

    assert _checked(rig.page(f"/?level=A1&reload=1&voice={KERSTIN}"), "voice") == [KERSTIN]
    assert _checked(rig.page(f"/?voice={KERSTIN}"), "voice") == [THORSTEN]  # only the reload reads it


@pytest.mark.parametrize(("piper", "told"), [("1.4.2", True), ("1.5.0", False), (None, False)])
def test_voice_hint_names_old_piper(tmp_path: Path, piper: str | None, told: bool) -> None:
    page = _voice_rig(tmp_path, THORSTEN, piper=piper).page()

    assert ("needs Piper 1.5 or newer and 1.4.2 is installed" in page) is told


@pytest.mark.parametrize(
    ("installed", "tts_voice"),
    [((THORSTEN, KERSTIN), THORSTEN), ((THORSTEN,), THORSTEN), ((KERSTIN,), KERSTIN), ((), KERSTIN)],
)
def test_voice_old_piper_said_installed_or_not(tmp_path: Path, installed: tuple[str, ...], tts_voice: str) -> None:
    page = _voice_rig(tmp_path, *installed, piper="1.4.2", tts_voice=tts_voice).page()

    assert page.count("needs Piper 1.5 or newer and 1.4.2 is installed") == 1
    assert "Stop Fehlerheft, run <code>uv tool upgrade piper-tts</code>, then start it again." in page


def test_voice_old_piper_upgrade_comes_before_download(tmp_path: Path) -> None:
    page = _voice_rig(tmp_path, THORSTEN, piper="1.4.2").page()

    assert page.index("uv tool upgrade piper-tts") < page.index(f"download_voices {KERSTIN}")
    assert "after the Piper upgrade above" in page
    assert "then reload this page" not in page


def test_voice_hint_reads_installed_piper_version(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Nothing on app.state is replaced: the app itself has to ask services for the version.
    monkeypatch.setattr(services, "installed_piper_version", lambda settings: "1.4.2")

    page = _rig(tmp_path).page()

    assert "needs Piper 1.5 or newer and 1.4.2 is installed" in page


def _other_language_rig(tmp_path: Path, voices: str | None) -> Rig:
    """A language that exists only in the override folder."""
    folder = tmp_path / "config" / "languages" / "xx"
    folder.mkdir(parents=True)
    packaged = Path(languages.__file__).parent / "de"
    for name in ("categories.toml", "scenarios.toml"):
        (folder / name).write_text((packaged / name).read_text(encoding="utf-8"), encoding="utf-8")
    if voices is not None:
        (folder / "voices.toml").write_text(voices, encoding="utf-8")
    settings = config.Settings(port=PORT, config_dir=tmp_path / "config", data_dir=tmp_path / "data", language="xx")
    store = Store(tmp_path / "data" / "test.db")
    app = web.create_app(settings, store, FakeChatModel())
    return Rig(TestClient(app, base_url=LOCAL, raise_server_exceptions=False), store)


def test_voice_language_without_voices_file_offers_tts_voice(tmp_path: Path) -> None:
    rig = _other_language_rig(tmp_path, None)
    rig.store.set_voice(KERSTIN)

    page = rig.page()

    assert f"Partner voice: {THORSTEN}" in page
    assert "Add another voice" not in page


def test_voice_language_with_invalid_voices_file_is_500(tmp_path: Path) -> None:
    response = _other_language_rig(tmp_path, "nonsense").client.get("/")

    assert response.status_code == 500
    assert "The voice list could not be read" in response.text


# endregion

# region Heading


@pytest.mark.parametrize(
    ("hour", "greeting"),
    [
        (4, "Guten Abend"),
        (5, "Guten Morgen"),
        (11, "Guten Morgen"),
        (12, "Guten Tag"),
        (17, "Guten Tag"),
        (18, "Guten Abend"),
    ],
)
def test_start_page_greeting_follows_local_hour(tmp_path: Path, hour: int, greeting: str) -> None:
    rig = _rig(tmp_path, now=datetime(2026, 12, 20, hour, tzinfo=UTC_PLUS_2).astimezone(UTC))

    assert f">{greeting}</h1>" in rig.page()


def test_start_page_dates_are_local(tmp_path: Path) -> None:
    late = datetime(2026, 12, 20, 23, 0, tzinfo=UTC)  # already Monday at UTC+2
    rig = _rig(tmp_path, now=late)
    session_id = _session(rig.store, "ended", started=late)

    page = rig.page()

    assert "Monday, 21 December" in page
    assert "21 Dec 2026" in _row(page, session_id)


def test_start_page_counts_sessions_and_shows_level(rig: Rig) -> None:
    rig.store.update_profile(level="B1")
    assert "0 sessions so far &middot; Level B1" in rig.page()
    _session(rig.store, "ended")

    assert "1 session so far" in rig.page()


# endregion

# region Banner


@pytest.mark.parametrize("status", ["reviewed", "active", "reviewing"])
def test_banner_absent_with_nothing_to_review(rig: Rig, status: str) -> None:
    _session(rig.store, status)

    assert "waiting for review" not in rig.page()


@pytest.mark.parametrize(("status", "path"), [("ended", ""), ("review_failed", "/review"), ("undecided", "/review")])
def test_banner_one_session_links_transcript_or_review(rig: Rig, status: str, path: str) -> None:
    session_id = _session(rig.store, status)

    page = rig.page()

    assert f"Session {session_id} is waiting for review" in page
    assert f'<a class="btn" href="{LOCAL}/sessions/{session_id}{path}">' in page


def test_banner_several_sessions_counts_and_links_newest(rig: Rig) -> None:
    _session(rig.store, "ended")
    newest = _session(rig.store, "review_failed")

    page = rig.page()

    assert "2 sessions are waiting for review" in page
    assert f'<a class="btn" href="{LOCAL}/sessions/{newest}/review">' in page


# endregion

# region Recent sessions


@pytest.mark.parametrize(
    ("status", "path", "label", "mistakes"),
    [
        ("active", "", "Active", None),
        ("ended", "", "To review", None),
        ("reviewing", "/review", "Reviewing", None),
        ("review_failed", "/review", "To review", None),
        ("undecided", "/review", "To review", "0"),
        ("reviewed", "/review", "Reviewed", "1"),
    ],
)
def test_sessions_table_row_per_status(rig: Rig, status: str, path: str, label: str, mistakes: str | None) -> None:
    session_id = _session(rig.store, status, scenario="cafe")

    row = _row(rig.page(), session_id)

    assert f'href="{LOCAL}/sessions/{session_id}{path}"' in row
    assert label in row
    assert "Ordering at a café" in row
    assert f"<td>{mistakes}</td>" in row if mistakes else "not reviewed" in row
    assert ("the review failed (boom)" in row) is (status == "review_failed")


def test_sessions_table_lists_every_session_newest_first(rig: Rig) -> None:
    ids = [_session(rig.store, "ended") for _ in range(7)]

    page = rig.page()

    assert [int(i) for i in re.findall(r">Session (\d+)</a>", page)] == ids[::-1]
    assert 'class="table-wrap home-sessions" tabindex="0" role="region" aria-labelledby="sessions-heading"' in page


@pytest.mark.parametrize(
    ("status", "deletable"),
    [
        ("active", False),
        ("ended", True),
        ("reviewing", False),
        ("review_failed", True),
        ("undecided", True),
        ("reviewed", True),
    ],
)
def test_sessions_table_delete_link_by_status(rig: Rig, status: str, deletable: bool) -> None:
    session_id = _session(rig.store, status)

    page = rig.page()

    link = f'href="{LOCAL}/sessions/{session_id}/delete">Delete<span class="visually-hidden"> session {session_id}<'
    assert (link in _row(page, session_id)) is deletable
    assert ("/delete" in page) is deletable
    assert '<span class="visually-hidden">Actions</span>' in page


def test_sessions_table_no_delete_links_during_review(rig: Rig) -> None:
    for status in ("ended", "reviewed", "reviewing"):
        _session(rig.store, status)

    page = rig.page()

    assert "/delete" not in page
    assert "or delete one, when it has finished" in page


def test_sessions_table_keeps_removed_scenario(rig: Rig) -> None:
    session_id = _session(rig.store, "ended", scenario="old_market")

    assert "old_market" in _row(rig.page(), session_id)


# endregion

# region Focus patterns


def test_focus_patterns_show_latest_mistake_and_count(rig: Rig) -> None:
    _session(rig.store, "reviewed")

    page = rig.page()

    assert "Perfekt with sein" in page
    assert '<del class="example-original" lang="de">habe</del>' in page
    assert '<ins class="example-corrected" lang="de">bin</ins>' in page
    assert "steer toward your 1 focus pattern." in page
    assert f'href="{LOCAL}/patterns"' in page


def test_focus_patterns_show_newer_of_two_mistakes(rig: Rig) -> None:
    _session(rig.store, "reviewed", started=NOW - timedelta(days=1))
    _session(rig.store, "reviewed", spans=("hat", "ist"))

    page = rig.page()

    assert '<del class="example-original" lang="de">hat</del>' in page
    assert '<ins class="example-corrected" lang="de">ist</ins>' in page
    assert ">habe</del>" not in page
    assert ">bin</ins>" not in page
    assert '2<span aria-hidden="true">&times;</span>' in page


def test_focus_patterns_empty_says_so(rig: Rig) -> None:
    page = rig.page()

    assert "None yet." in page
    assert "No focus patterns to steer toward yet." in page


def test_recent_sessions_deleted_while_page_is_made_left_out(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    gone, kept = _session(rig.store, "ended"), _session(rig.store, "ended")
    real = rig.store.session_counts

    def counts_after_deletion() -> dict[int, SessionCounts]:
        return {key: count for key, count in real().items() if key != gone}

    monkeypatch.setattr(rig.store, "session_counts", counts_after_deletion)

    page = rig.page()

    assert f">Session {kept}</a>" in page
    assert f">Session {gone}</a>" not in page


def test_active_session_offers_continue(rig: Rig) -> None:
    session_id = _session(rig.store, "active")

    page = rig.page()

    assert f'href="{LOCAL}/sessions/{session_id}">Continue your session' in page
    assert "Start speaking" not in page
    assert "steer toward" not in page


# endregion
