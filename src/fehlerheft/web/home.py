"""The Home screen: start a conversation and see what waits for a review (FR1.2, FR1.3, FR3.3, FR4.1, FR9).

``GET /`` draws the page; ``GET /scenarios`` returns only the scenario list, which HTMX swaps in when the learner
changes the level. Without JavaScript the same choice is made by reloading ``GET /?level=...``. Starting a session is
in ``web.sessions``.

The clock and time zone are read from ``app.state``: the greeting and dates are the computer's local time while the
store stays in UTC.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from fastapi import APIRouter, Request, Response
from fastapi.responses import HTMLResponse

from fehlerheft import memory, services
from fehlerheft.languages import LEVELS
from fehlerheft.store import Mistake, Pattern, ReviewState, Session
from fehlerheft.web.common import Refusal, format_local, render, settings_of, store_of
from fehlerheft.web.sessions import scenarios_of, session_voice, voice_choices, voices_of

__all__ = ["router"]

# region Constants and types

router = APIRouter()


@dataclass(frozen=True)
class _SessionRow:
    """One line of the Recent sessions table."""

    id: int
    date: str
    scenario: str
    level: str
    state: ReviewState
    mistakes: int | None
    """Accepted mistakes; ``None`` until the session has been reviewed."""
    url: str
    failure: str | None
    """Why the last review failed, if it did."""


# endregion

# region Public API


@router.get("/", response_class=HTMLResponse, name="start_page")
def start_page(
    request: Request,
    level: str | None = None,
    scenario: str | None = None,
    reload: bool = False,
    recasts: bool = False,
    keep_audio: bool = False,
    voice: str | None = None,
) -> Response:
    """Show the start form, the focus patterns, what waits for a review and every session.

    Args:
        request: The request.
        level: The level whose scenarios to offer; the profile's when left out or unknown.
        scenario: The scenario to keep selected, if it is offered at that level.
        reload: Set by the form's no-JavaScript level reload; the switches and voice then come from the query.
        recasts: With ``reload``, whether the recasts switch was on.
        keep_audio: With ``reload``, whether the keep-recordings switch was on.
        voice: With ``reload``, the voice that was selected.
    """
    store = store_of(request)
    profile = store.get_profile()
    chosen_level = level if level in LEVELS else profile.level
    now = request.app.state.clock().astimezone(request.app.state.timezone)
    sessions = store.list_sessions()
    rows = _rows(request, sessions)
    context = {
        "profile": profile,
        "recasts": recasts if reload else profile.recasts_enabled,
        "keep_audio": keep_audio if reload else profile.keep_audio,
        "levels": LEVELS,
        **_voices(request, voice if reload else None),
        **_picker(request, chosen_level, scenario),
        "greeting": _greeting(now.hour),
        "today": f"{now:%A}, {now.day} {now:%B}",
        "rows": rows,
        "waiting": [row for row in rows if row.state == "to_review"],
        "focus": _focus(request, now),
        "active": store.active_session(),
        "reviewing": store.active_review(),
    }
    return render(request, "index.html", context)


@router.get("/scenarios", response_class=HTMLResponse, name="scenario_list")
def scenario_list(request: Request, level: str, scenario: str | None = None) -> Response:
    """Return the scenario list for a level, keeping ``scenario`` selected if the level offers it."""
    if level not in LEVELS:
        msg = f"Choose a level: {', '.join(LEVELS)}."
        raise Refusal(422, msg)
    return render(request, "_scenarios.html", _picker(request, level, scenario))


# endregion

# region Helpers


def _picker(request: Request, level: str, wanted: str | None) -> dict[str, object]:
    """The scenario list for ``level``: those offered first, then the rest, and which one is selected."""
    scenarios = scenarios_of(request)
    offered = [s for s in scenarios if level in s.levels]
    keys = [s.key or "" for s in offered]
    selected = wanted if wanted in keys else next(iter(keys), None)
    return {
        "level": level,
        "offered": offered,
        "unoffered": [s for s in scenarios if level not in s.levels],
        "selected": selected,
    }


def _voices(request: Request, wanted: str | None) -> dict[str, object]:
    """The voice choices, the selected one, how to add each missing voice, and which need a newer Piper."""
    settings = settings_of(request)
    choices = voice_choices(request)
    selected = wanted if wanted in choices else session_voice(request) or settings.tts_voice
    voice_dir = settings.voice_dir or settings.data_dir / "voices"
    addable, outdated = [], []
    for voice in voices_of(request):
        label = f"{voice.label} ({voice.gender})"
        version = request.app.state.piper_version() if voice.min_piper else None
        too_old = services.piper_too_old(version, voice.min_piper)
        if too_old:  # installed or not: Piper cannot load it either way
            outdated.append({"label": label, "needs": voice.min_piper, "piper": version})
        if voice.name == settings.tts_voice or services.voice_installed(voice_dir, voice.name):
            continue
        command = services.voice_download_command(voice.name, voice_dir)
        addable.append({"label": label, "command": command, "after_upgrade": too_old})
    return {"voices": choices, "selected_voice": selected, "addable_voices": addable, "outdated_voices": outdated}


def _greeting(hour: int) -> str:
    if 5 <= hour < 12:
        return "Guten Morgen"
    if 12 <= hour < 18:
        return "Guten Tag"
    return "Guten Abend"


def _rows(request: Request, sessions: list[Session]) -> list[_SessionRow]:
    counts = store_of(request).session_counts()  # read after the sessions, so it covers all of them
    titles = {s.key: s.title for s in scenarios_of(request)}
    rows = []
    for session in sessions:
        count = counts[session.id]
        on_transcript = session.status in ("active", "ended")
        rows.append(
            _SessionRow(
                id=session.id,
                date=format_local(request, session.started_at),
                scenario=_title(titles, session.scenario_key),
                level=session.level,
                state=count.review_state,
                mistakes=count.accepted if session.status == "reviewed" else None,
                url=str(request.url_for("show_session" if on_transcript else "show_review", session_id=session.id)),
                failure=session.review_error if session.status == "review_failed" else None,
            )
        )
    return rows


def _title(titles: dict[str | None, str], key: str | None) -> str:
    """The scenario's title; its key when the scenario file no longer has it."""
    return titles.get(key, key or "Free chat")


def _focus(request: Request, now: datetime) -> list[tuple[Pattern, Mistake | None]]:
    """The patterns a new session would steer toward, each with its latest accepted mistake."""
    store = store_of(request)
    patterns = memory.top_focus_patterns(store, settings_of(request), now)
    latest = store.latest_accepted_mistakes(p.pattern_key for p in patterns)
    return [(p, latest.get(p.pattern_key)) for p in patterns]


# endregion
