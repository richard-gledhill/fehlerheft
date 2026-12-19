"""Session routes: start a session, hold a typed conversation, edit turns, ask for help, end (FR1, FR2, FR3.3, FR9).

The routes are plain blocking functions, so Starlette runs them in its thread pool and a slow model call never blocks
other requests. Pages work without JavaScript (forms post and redirect); HTMX only swaps the conversation in place.
A route that HTMX calls answers with a fragment when the request has the ``HX-Request`` header and with a full page or
a redirect otherwise. A fragment that carries a message the learner must see is sent with ``X-Fragment: 1`` so the
base layout swaps it in even though its status is an error.

Learner turns are edited with ``PATCH /turns/{id}``, which needs HTMX. The review button on the transcript is
disabled until the review flow arrives (Phase 1 Checkpoint 3).
"""

from __future__ import annotations

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Form, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException

from fehlerheft import tutor
from fehlerheft.languages import LEVELS, LanguageDataError, Scenario, load_scenarios
from fehlerheft.models import ModelError
from fehlerheft.store import ConflictError, Session, Store, Turn

__all__ = ["MAX_TURN_CHARS", "Refusal", "router"]

# region Constants and types

_logger = logging.getLogger(__name__)

MAX_TURN_CHARS = 1000
"""The longest typed turn, in characters; a longer one is rejected with a message."""

_EDITABLE = ("active", "ended", "review_failed")
_LISTED = ("ended", "review_failed")
_FRAGMENT_HEADER = {"X-Fragment": "1"}

router = APIRouter()


# endregion

# region Errors


class Refusal(HTTPException):
    """A refused request; ``detail`` is the message shown to the learner."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(status_code=status_code, detail=message)


# endregion

# region Public API


@router.get("/", response_class=HTMLResponse, name="start_page")
def start_page(request: Request) -> Response:
    """Show the start form (level, scenario, recasts), the active session and the sessions awaiting review."""
    store = _store(request)
    context = {
        "profile": store.get_profile(),
        "levels": LEVELS,
        "scenarios": _scenarios(request),
        "active": store.active_session(),
        "reviewing": store.active_review(),
        "waiting": [s for s in store.list_sessions() if s.status in _LISTED],
    }
    return _render(request, "index.html", context)


@router.post("/sessions", name="start_session")
def start_session(
    request: Request,
    level: Annotated[str, Form()],
    scenario: Annotated[str, Form()] = "",
    recasts: Annotated[bool, Form()] = False,
) -> Response:
    """Save level and recasts to the profile, start a session and store the partner's opening line as turn 0.

    An active session is continued instead. If the model cannot answer, the session is still created and its page
    offers to try the opening line again.
    """
    store = _store(request)
    if (active := store.active_session()) is not None:
        return _see_session(active.id)
    if store.active_review() is not None:
        msg = "A review is still running. Start a new session when it has finished."
        raise Refusal(409, msg)
    if level not in LEVELS:
        msg = f"Choose a level: {', '.join(LEVELS)}."
        raise Refusal(422, msg)
    chosen = _scenario(request, scenario)
    store.update_profile(level=level, recasts_enabled=recasts)
    session = store.start_session(level=level, scenario_key=chosen.key, live_model=_settings(request).live_model)
    store.set_session_focus(session.id, [])  # Phase 1 Checkpoint 3 passes the top focus patterns here
    _answer(request, session)
    return _see_session(session.id)


@router.get("/sessions/{session_id}", response_class=HTMLResponse, name="show_session")
def show_session(request: Request, session_id: int) -> Response:
    """Show the conversation; its learner turns are editable while the session allows edits."""
    return _session_page(request, session_id)


@router.post("/sessions/{session_id}/turns", name="add_turn")
def add_turn(request: Request, session_id: int, text: Annotated[str, Form()] = "") -> Response:
    """Store a typed learner turn and the partner's reply; a model error keeps the turn and offers a retry."""
    store = _store(request)
    session = _active(request, session_id)
    cleaned = text.strip()
    if problem := _turn_problem(cleaned):
        return _session_page(request, session_id, error=problem, status=422, draft=text)
    store.add_turn(session.id, role="learner", text=cleaned, input_mode="typed")  # a ConflictError answers 409
    answer_error = _answer(request, session)
    return _after_change(request, session_id, error=answer_error)


@router.post("/sessions/{session_id}/reply", name="retry_reply")
def retry_reply(request: Request, session_id: int) -> Response:
    """Ask the partner again for the opening line or the reply to the learner's last turn."""
    session = _active(request, session_id)
    error = _answer(request, session)
    return _after_change(request, session_id, error=error)


@router.patch("/turns/{turn_id}", response_class=HTMLResponse, name="edit_turn")
def edit_turn(request: Request, turn_id: int, text: Annotated[str, Form()] = "") -> Response:
    """Change what a learner turn says for the review; the partner never replies to an edit.

    Raises:
        Refusal: Not raised; an empty or too long text answers 422 and a turn that cannot be edited answers 409,
            both with the turn's fragment and a message.
    """
    store = _store(request)
    turn = store.get_turn(turn_id)
    editable = store.get_session(turn.session_id).status in _EDITABLE
    cleaned = text.strip()
    if problem := _turn_problem(cleaned):
        return _render(
            request,
            "_turn.html",
            {"turn": turn, "editable": editable, "error": problem},
            422,
            headers=_FRAGMENT_HEADER,
        )
    try:
        updated = store.edit_turn_text(turn_id, cleaned)
    except ConflictError as error:
        return _render(
            request, "_turn.html", {"turn": turn, "editable": False, "error": str(error)}, 409, headers=_FRAGMENT_HEADER
        )
    return _render(request, "_turn.html", {"turn": updated, "editable": True, "saved": True})


@router.post("/sessions/{session_id}/help/{kind}", response_class=HTMLResponse, name="help")
def help_command(request: Request, session_id: int, kind: str) -> Response:
    """Answer a help command about the partner's last reply; the answer is shown inline and is not a turn."""
    if kind not in tutor.HELP_KINDS:
        msg = f"There is no help command {kind!r}."
        raise Refusal(404, msg)
    session = _active(request, session_id)
    partner = [t for t in _store(request).list_turns(session.id) if t.role == "partner"]
    if not partner:
        return _session_page(request, session_id, error="There is no reply to help with yet.", status=409)
    try:
        answer = tutor.help_reply(
            request.app.state.chat_model, _settings(request), session, kind, partner[-1].text_final
        ).text
    except ModelError as error:
        _logger.warning("Help %s failed in session %s: %s", kind, session_id, error)
        return _session_page(request, session_id, error=f"The help could not be written: {error}", status=502)
    return _session_page(request, session_id, help_text=answer, help_kind=kind)


@router.post("/sessions/{session_id}/end", name="end_session")
def end_session(request: Request, session_id: int) -> Response:
    """End the session and show its transcript for last edits (the review starts from there)."""
    _store(request).end_session(session_id)
    return _see_session(session_id)


# endregion

# region Helpers


def _store(request: Request) -> Store:
    store: Store = request.app.state.store
    return store


def _settings(request: Request) -> Any:
    return request.app.state.settings


def _render(
    request: Request,
    name: str,
    context: dict[str, Any],
    status: int = 200,
    *,
    headers: dict[str, str] | None = None,
) -> Response:
    templates: Jinja2Templates = request.app.state.templates
    return templates.TemplateResponse(request, name, context, status_code=status, headers=headers)


def _see_session(session_id: int) -> Response:
    return RedirectResponse(f"/sessions/{session_id}", status_code=303)


def _is_htmx(request: Request) -> bool:
    return request.headers.get("hx-request") == "true"


def _scenarios(request: Request) -> list[Scenario]:
    settings = _settings(request)
    try:
        return load_scenarios(settings.language, settings.language_override_dir)
    except LanguageDataError as error:
        _logger.exception("Cannot load the scenarios")
        msg = f"The scenario list could not be read: {error}"
        raise Refusal(500, msg) from error


def _scenario(request: Request, key: str) -> Scenario:
    for scenario in _scenarios(request):
        if (scenario.key or "") == key:
            return scenario
    msg = "Choose one of the listed scenarios."
    raise Refusal(422, msg)


def _active(request: Request, session_id: int) -> Session:
    session = _store(request).get_session(session_id)
    if session.status != "active":
        msg = "This session has ended, so it takes no new turns."
        raise Refusal(409, msg)
    return session


def _turn_problem(text: str) -> str | None:
    if not text:
        return "Write something first."
    if len(text) > MAX_TURN_CHARS:
        return f"That is too long ({len(text)} characters). Keep a turn under {MAX_TURN_CHARS}."
    return None


def _answer(request: Request, session: Session) -> str | None:
    """Store the partner's opening line or reply to the last learner turn; return a message if the model failed."""
    store = _store(request)
    turns = store.list_turns(session.id)
    if turns and turns[-1].role == "partner":
        msg = "The partner has already answered."
        raise Refusal(409, msg)
    scenario = _scenario_of(request, session)
    profile = store.get_profile()
    prompt = tutor.build_system_prompt(session.level, scenario, profile.recasts_enabled, [])
    settings = _settings(request)
    chat_model = request.app.state.chat_model
    try:
        if turns:
            partner = tutor.reply(chat_model, settings, session, turns, prompt)
        else:
            partner = tutor.opening_line(chat_model, settings, session, prompt)
    except ModelError as error:
        _logger.warning("The partner could not answer in session %s: %s", session.id, error)
        return f"The partner could not answer: {error}"
    try:
        store.add_turn(
            session.id,
            role="partner",
            text=partner.text,
            llm_ms=partner.llm_ms,
            expected_last_role="learner" if turns else "none",
        )
    except ConflictError as error:
        _logger.warning("The partner's line was dropped in session %s: %s", session.id, error)
        return str(error)
    return None


def _scenario_of(request: Request, session: Session) -> Scenario:
    for scenario in _scenarios(request):
        if scenario.key == session.scenario_key:
            return scenario
    # The scenario file was edited after the session started: fall back to free chat rather than lose the session.
    return next(s for s in _scenarios(request) if s.is_free_chat)


def _after_change(request: Request, session_id: int, *, error: str | None) -> Response:
    if _is_htmx(request) or error:
        return _session_page(request, session_id, error=error, status=502 if error else 200)
    return _see_session(session_id)


def _session_page(
    request: Request,
    session_id: int,
    *,
    error: str | None = None,
    status: int = 200,
    draft: str = "",
    help_text: str | None = None,
    help_kind: str | None = None,
) -> Response:
    store = _store(request)
    session = store.get_session(session_id)
    turns = store.list_turns(session_id)
    context = {
        "session": session,
        "turns": turns,
        "editable": session.status in _EDITABLE,
        "scenario": _scenario_of(request, session),
        "pending": _pending(turns) if session.status == "active" else False,
        "error": error,
        "draft": draft,
        "help_text": help_text,
        "help_kind": help_kind,
        "help_kinds": tutor.HELP_KINDS,
        "max_chars": MAX_TURN_CHARS,
    }
    if _is_htmx(request):
        headers = _FRAGMENT_HEADER if error else None
        return _render(request, "_conversation.html", context, status, headers=headers)
    return _render(request, "session.html", context, status)


def _pending(turns: list[Turn]) -> bool:
    """Whether the partner owes the learner a line (no opening yet, or the last turn is the learner's)."""
    return not turns or turns[-1].role == "learner"


# endregion
