"""Tests for the Patterns screen: the list with its chips and chart, and one pattern's detail.

Covers: FR4, FR4.2
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import pytest
from fakes import FakeChatModel
from fastapi.testclient import TestClient

from fehlerheft import config, web
from fehlerheft.store import Mistake, NewPattern, ProposedMistake, ReviewResult, Store

# region Test helpers

PORT = 8765
LOCAL = f"http://127.0.0.1:{PORT}"
NOW = datetime(2026, 12, 20, 19, 0, tzinfo=UTC)
HTMX = {"HX-Request": "true"}
CATEGORIES = {"order": "word_order", "dative": "case", "sein": "perfekt_auxiliary"}


@dataclass
class Rig:
    client: TestClient
    store: Store

    def page(self, path: str = "/patterns", **headers: str) -> str:
        response = self.client.get(path, headers=headers)
        assert response.status_code == 200
        return response.text


@dataclass(frozen=True)
class Said:
    """A mistake in its own turn: its pattern and the decision (``None`` leaves it proposed)."""

    key: str
    accept: bool | None = True
    original: str = "habe"
    corrected: str = "bin"
    sentence: str = "Ich habe gegangen."
    fixed: str = "Ich bin gegangen."
    why: str = "Movement takes sein."


def _rig(tmp_path: Path, **overrides: int) -> Rig:
    settings = config.Settings(port=PORT, config_dir=tmp_path / "config", data_dir=tmp_path / "data", **overrides)
    store = Store(tmp_path / "data" / "test.db")
    app = web.create_app(settings, store, FakeChatModel())
    app.state.clock = lambda: NOW
    return Rig(TestClient(app, base_url=LOCAL), store)


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return _rig(tmp_path)


def _reviewed(store: Store, *said: Said, days_ago: int = 1, correct: Sequence[str] = ()) -> int:
    """A reviewed session with one learner turn per mistake; returns its id."""
    when = NOW - timedelta(days=days_ago)
    session = store.start_session(level="A2", scenario_key=None, live_model="m", now=when)
    turns = [store.add_turn(session.id, role="learner", text=s.sentence, now=when) for s in said]
    store.end_session(session.id, now=when)
    store.set_session_status(session.id, "reviewing", expected="ended", now=when)
    mistakes = [
        ProposedMistake(
            turn.id, s.original, s.corrected, s.fixed, CATEGORIES.get(s.key, "vocabulary"), s.key, s.why, 0.9
        )
        for turn, s in zip(turns, said, strict=True)
    ]
    patterns = [
        NewPattern(s.key, CATEGORIES.get(s.key, "vocabulary"), f"About {s.key}.", f"Beispiel {s.key}.") for s in said
    ]
    result = ReviewResult(mistakes, patterns, list(correct))
    for stored, s in zip(store.record_review(session.id, result, now=when), said, strict=True):
        if s.accept is not None:
            store.set_mistake_status(stored.id, "accepted" if s.accept else "rejected")
    return session.id


def _rows(page: str) -> dict[str, str]:
    """The table's rows by pattern key, in page order."""
    return {m[1]: m[0] for m in re.finditer(r'<tr data-key="([^"]*)".*?</tr>', page, re.S)}


def _chart(row: str) -> str:
    """The text equivalent of a row's bar chart."""
    (text,) = re.findall(r"Mistakes per review, oldest first: (.*?)\.</span>", row)
    return text


def _bars(row: str) -> list[str]:
    return re.findall(r'style="--share: ([\d.]+)"', row)


def _chips(page: str) -> list[tuple[str, str]]:
    found = re.findall(r'data-filter="([^"]*)" aria-pressed="\w+">(.*?)<span class="visually-hidden">', page)
    return [(key, label.replace(" &middot; ", " ")) for key, label in found]


def _examples(page: str) -> list[tuple[str, str]]:
    """Each example of the detail panel: its session link and the learner's sentence, marks included."""
    panel = page.split('id="pattern-detail"')[1]
    return re.findall(
        r'<a href="[^"]*(/sessions/\d+/review)">Session \d+</a>\s*<p class="pattern-said">.*?<span lang="de">(.*?)</span></p>',
        panel,
        re.S,
    )


def _fixed(page: str) -> list[str]:
    return re.findall(r'<p class="pattern-fixed">.*?<span lang="de">(.*?)</span></p>', page, re.S)


# endregion

# region GET /patterns


def test_patterns_page_chips_count_accepted_mistakes(rig: Rig) -> None:
    _reviewed(rig.store, *[Said("order")] * 3, Said("dative"), Said("sein", accept=False))
    _reviewed(rig.store, Said("sein", accept=None))

    page = rig.page()

    # Most mistakes first, which here is not the order by name.
    assert _chips(page) == [("", "All 4"), ("word_order", "Word order 3"), ("case", "Case 1")]
    assert "Accepted mistakes by category: Word order 3, Case 1." in page


def test_patterns_page_pattern_with_only_kept_counts_uses_its_own_example(rig: Rig) -> None:
    session_id = _reviewed(rig.store, Said("sein", original="deleted words"))
    rig.store.delete_session(session_id, keep_counts=True)
    (pattern,) = rig.store.list_patterns()

    page = rig.page(f"/patterns/{pattern.pattern_key}")

    assert '<td class="pattern-count">1</td>' in page
    assert f'<p class="pattern-rule">{pattern.description_en}</p>' in page
    assert f'<p lang="de">{pattern.example_correct}</p>' in page
    assert "You deleted the sessions with your own examples" in page
    assert "From your sessions" not in page
    assert "deleted words" not in page


def test_patterns_page_rows_show_counts_and_latest_example(rig: Rig) -> None:
    _reviewed(rig.store, Said("sein", original="older"), Said("dative"), days_ago=3)
    _reviewed(rig.store, Said("sein", original="newer"), days_ago=2)
    _reviewed(rig.store, Said("sein", accept=False, original="rejected"), Said("order", accept=False))

    rows = _rows(rig.page())

    assert list(rows) == ["sein", "dative"]  # most often wrong first; a rejected-only pattern is not listed
    assert '<td class="pattern-count">2</td>' in rows["sein"]
    assert '<td class="pattern-count">1</td>' in rows["dative"]
    assert '<td class="pattern-category">Perfekt auxiliary</td>' in rows["sein"]
    assert re.search(r'<a class="pattern-name"[^>]*>About sein\.</a>', rows["sein"])
    assert 'lang="de">newer</del>' in rows["sein"]
    assert 'lang="de">bin</ins>' in rows["sein"]
    assert 'data-category="perfekt_auxiliary"' in rows["sein"]
    assert 'data-search="About sein. | Perfekt auxiliary | newer | bin"' in rows["sein"]


def test_patterns_page_chart_covers_last_five_decided_sessions(rig: Rig) -> None:
    first = _reviewed(rig.store, Said("dative"), days_ago=9)  # pushed out by five later ones
    ids = [_reviewed(rig.store, *[Said("sein")] * n, days_ago=8 - n) for n in (1, 2)]
    ids.append(_reviewed(rig.store, Said("sein", accept=False), days_ago=4))
    ids += [_reviewed(rig.store, Said("sein"), days_ago=d) for d in (3, 2)]
    undecided = _reviewed(rig.store, Said("sein"), Said("sein", accept=None))

    rows = _rows(rig.page())

    counts = (1, 2, 0, 1, 1)
    assert _chart(rows["sein"]) == ", ".join(f"Session {i}: {n}" for i, n in zip(ids, counts, strict=True))
    assert _bars(rows["sein"]) == ["0.5", "1.0", "0.0", "0.5", "0.5"]
    assert rows["sein"].count("bar-none") == 1
    # No recent mistake: still listed, with five empty places.
    assert _chart(rows["dative"]) == ", ".join(f"Session {i}: 0" for i in ids)
    assert _bars(rows["dative"]) == ["0.0"] * 5
    assert rows["dative"].count("bar-none") == 5
    assert f"Session {first}:" not in rows["sein"]
    assert f"Session {undecided}:" not in rows["sein"]


def test_patterns_page_chart_with_fewer_than_five_sessions(rig: Rig) -> None:
    only = _reviewed(rig.store, Said("sein"))

    row = _rows(rig.page())["sein"]

    assert _chart(row) == f"Session {only}: 1"
    assert _bars(row) == ["1.0"]


def test_patterns_page_chart_without_decided_session_says_so(rig: Rig) -> None:
    _reviewed(rig.store, Said("sein"), Said("dative", accept=None))

    row = _rows(rig.page())["sein"]

    assert "No finished review" in row
    assert 'class="bars"' not in row


def test_patterns_page_status_is_focus_mastered_or_none(tmp_path: Path) -> None:
    rig = _rig(tmp_path, focus_count=1)
    _reviewed(rig.store, Said("sein"), Said("sein"), Said("dative"), Said("order"), days_ago=2)
    session = _reviewed(rig.store, days_ago=1, correct=("order",) * 3)
    assert rig.store.pattern_history("order")[-1].session_id == session

    rows = _rows(rig.page())

    assert list(rows) == ["sein", "dative", "order"]  # the mastered one stays listed
    assert [key for key, row in rows.items() if ">Focus</span>" in row] == ["sein"]
    assert [key for key, row in rows.items() if "Mastered</span>" in row] == ["order"]
    assert [key for key, row in rows.items() if '"visually-hidden">None</span>' in row] == ["dative"]


def test_patterns_page_empty_says_so(rig: Rig) -> None:
    _reviewed(rig.store, Said("sein", accept=False))

    page = rig.page()

    assert "Nothing yet" in page
    assert "data-pattern-tools" not in page
    assert "<table" not in page


def test_patterns_page_controls_wait_for_the_script(rig: Rig) -> None:
    _reviewed(rig.store, Said("sein"))

    page = rig.page()

    assert '<div class="pattern-tools" data-pattern-tools hidden>' in page
    assert "<tr hidden" not in page
    assert f'<script src="{LOCAL}/static/patterns.js" defer></script>' in page
    assert rig.client.get("/static/patterns.js").status_code == 200
    assert "patterns.js" not in rig.page("/")


def test_patterns_page_selects_nothing(rig: Rig) -> None:
    _reviewed(rig.store, Said("sein"))

    page = rig.page()

    assert 'aria-selected="true"' not in page
    assert "Choose a pattern" in page


# endregion

# region GET /patterns/{pattern_key}


@pytest.mark.parametrize("key", ["verb.second", "a/b", "was?#100%", "für immer"])
def test_pattern_link_opens_the_key_it_names(rig: Rig, key: str) -> None:
    _reviewed(rig.store, Said(key), Said("sein"))
    url = f"/patterns/{quote(key, safe='')}"

    link = re.search(rf'<a class="pattern-name"[^>]*href="{re.escape(url)}#pattern-detail"[^>]*>', rig.page())

    assert link is not None
    for attribute in (
        f'hx-get="{url}"',
        'hx-target="#pattern-detail"',
        'hx-swap="outerHTML"',
        'hx-push-url="true"',
        'hx-sync="closest table:replace"',
    ):
        assert attribute in link[0]
    fragment = rig.page(url, **HTMX)
    assert f"About {key}." in fragment
    assert "About sein." not in fragment


def test_pattern_fragment_is_the_panel_only(rig: Rig) -> None:
    _reviewed(rig.store, Said("sein"))

    response = rig.client.get("/patterns/sein", headers=HTMX)

    assert response.text.count('<section id="pattern-detail"') == 1
    assert re.findall(r"<title>(.*?)</title>", response.text) == ["About sein. - Patterns - Fehlerheft"]
    assert "<html" not in response.text
    assert "<table" not in response.text
    assert response.headers["vary"] == "HX-Request, HX-History-Restore-Request"


@pytest.mark.parametrize("headers", [{}, {"HX-Request": "true", "HX-History-Restore-Request": "true"}])
def test_pattern_page_has_the_list_with_one_row_selected(rig: Rig, headers: dict[str, str]) -> None:
    _reviewed(rig.store, Said("sein"), Said("dative"))

    page = rig.page("/patterns/dative", **headers)

    rows = _rows(page)
    assert "<html" in page
    assert re.findall(r"<title>(.*?)</title>", page) == ["About dative. - Patterns - Fehlerheft"]
    assert [key for key, row in rows.items() if 'aria-selected="true"' in row] == ["dative"]
    assert [key for key, row in rows.items() if 'aria-current="true"' in row] == ["dative"]
    assert 'data-key="dative" aria-labelledby="pattern-detail-title"' in page


def test_pattern_detail_shows_rule_and_accepted_examples(rig: Rig) -> None:
    old = _reviewed(rig.store, Said("sein", sentence="Eins.", why="Old rule."), days_ago=5)
    new = _reviewed(rig.store, Said("sein", sentence="Zwei.", fixed="Zwei richtig.", why="New rule."), days_ago=3)
    _reviewed(rig.store, Said("sein", accept=False, sentence="Abgelehnt.", why="Rejected rule."), days_ago=2)
    _reviewed(rig.store, Said("dative", sentence="Anderes.", why="Other rule."), correct=("sein", "sein"))

    panel = rig.page("/patterns/sein", **HTMX)

    assert '<p class="pattern-rule">New rule.</p>' in panel
    assert _examples(panel) == [(f"/sessions/{new}/review", "Zwei."), (f"/sessions/{old}/review", "Eins.")]
    assert _fixed(panel) == ["Zwei richtig.", 'Ich <mark class="fix">bin</mark> gegangen.']
    assert "Times wrong: 2 &middot; Times right: 2" in panel
    assert "Perfekt auxiliary</span>" in panel
    assert f'href="{LOCAL}/">' in panel  # Start a session
    assert "Show all" not in panel


def test_pattern_detail_folds_older_examples(rig: Rig) -> None:
    for day in (5, 4, 3, 2, 1):
        _reviewed(rig.store, Said("sein", sentence=f"Tag {day}."), days_ago=day)

    panel = rig.page("/patterns/sein", **HTMX)

    shown, folded = panel.split("<details")
    assert [said for _, said in _examples(shown)] == ["Tag 1.", "Tag 2.", "Tag 3."]
    assert re.findall(r'lang="de">(Tag \d\.)</span>', folded) == ["Tag 4.", "Tag 5."]
    assert "<summary>Show all 5</summary>" in folded


def test_pattern_detail_marks_only_the_spans(rig: Rig) -> None:
    _reviewed(rig.store, Said("sein"))

    panel = rig.page("/patterns/sein", **HTMX)

    assert [said for _, said in _examples(panel)] == ["Ich <mark>habe</mark> gegangen."]
    assert _fixed(panel) == ['Ich <mark class="fix">bin</mark> gegangen.']
    assert "The part to change" not in panel


def test_pattern_detail_missing_span_is_named_beside_sentence(rig: Rig) -> None:
    _reviewed(rig.store, Said("sein", original="xyz", corrected="qqq"))

    panel = rig.page("/patterns/sein", **HTMX)

    assert [said for _, said in _examples(panel)] == ["Ich habe gegangen."]
    assert _fixed(panel) == ["Ich bin gegangen."]
    assert "The part to change: <mark>xyz</mark>" in panel


def test_pattern_detail_escapes_the_marked_sentences(rig: Rig) -> None:
    said = Said("sein", original="<b>", corrected="&", sentence="A <b> & <i>.", fixed="A & & <i>.")
    _reviewed(rig.store, said)

    panel = rig.page("/patterns/sein", **HTMX)

    assert [text for _, text in _examples(panel)] == ["A <mark>&lt;b&gt;</mark> &amp; &lt;i&gt;."]
    assert _fixed(panel) == ['A <mark class="fix">&amp;</mark> &amp; &lt;i&gt;.']


@pytest.mark.parametrize(("key", "chip"), [("sein", "Focus"), ("order", "Mastered")])
def test_pattern_detail_shows_its_status_chip(tmp_path: Path, key: str, chip: str) -> None:
    rig = _rig(tmp_path, focus_count=1)
    _reviewed(rig.store, Said("sein"), Said("sein"), Said("order"), days_ago=2)
    _reviewed(rig.store, days_ago=1, correct=("order",) * 3)

    panel = rig.page(f"/patterns/{key}", **HTMX)

    assert re.findall(r"(Focus|Mastered)</span>", panel) == [chip]


@pytest.mark.parametrize("path", ["/patterns", "/patterns/sein"])
def test_patterns_full_page_varies_on_htmx_headers(rig: Rig, path: str) -> None:
    _reviewed(rig.store, Said("sein"))

    assert rig.client.get(path).headers["vary"] == "HX-Request, HX-History-Restore-Request"


def test_patterns_page_unloadable_categories_show_their_keys(rig: Rig, tmp_path: Path) -> None:
    _reviewed(rig.store, Said("sein"))
    override = tmp_path / "config" / "languages" / "de"
    override.mkdir(parents=True)
    (override / "categories.toml").write_text("not toml [", encoding="utf-8")

    page = rig.page()

    assert _chips(page)[1:] == [("perfekt_auxiliary", "perfekt_auxiliary 1")]
    assert '<td class="pattern-category">perfekt_auxiliary</td>' in _rows(page)["sein"]


def test_patterns_page_leaves_out_pattern_decided_meanwhile(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    _reviewed(rig.store, Said("sein"), Said("dative"))
    real = rig.store.latest_accepted_mistakes

    def rejected_in_another_tab(keys: Iterable[str]) -> dict[str, Mistake]:
        return {key: mistake for key, mistake in real(keys).items() if key != "sein"}

    monkeypatch.setattr(rig.store, "latest_accepted_mistakes", rejected_in_another_tab)

    assert list(_rows(rig.page())) == ["dative"]


@pytest.mark.parametrize("key", ["gone", "rejected", "a%2Fb", ""])
def test_pattern_unknown_key_is_404(rig: Rig, key: str) -> None:
    _reviewed(rig.store, Said("sein"), Said("rejected", accept=False))

    page = rig.client.get(f"/patterns/{key}")
    fragment = rig.client.get(f"/patterns/{key}", headers=HTMX)

    assert page.status_code == fragment.status_code == 404
    assert fragment.headers["hx-retarget"] == "#flash"


# endregion
