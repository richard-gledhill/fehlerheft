"""Review routes: run the review, decide on its mistakes, show the patterns (FR3, FR3.2, FR4, FR4.2, NFR4, NFR5).

``POST /sessions/{id}/review`` marks the session ``reviewing`` and hands the review to a runner (a background thread
in the app, a synchronous call in tests). The review page polls with HTMX until the session is ``reviewed`` or
``review_failed``. The review model never shares VRAM with the live model (NFR4): ``services.Handover`` stops the
warm-up and, if the review model differs, unloads the live model and Whisper when the review job starts (not when the
session ends, and not in the request), and unloads the review model after the review.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Form, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse

from fehlerheft import audio, review, services
from fehlerheft.config import Settings
from fehlerheft.languages import LanguageDataError, load_categories
from fehlerheft.models import ChatModel, ModelError
from fehlerheft.store import ConflictError, Mistake, Session, SessionStatus, Store, StoreError
from fehlerheft.web.common import Refusal, is_htmx, render, settings_of, store_of

__all__ = ["ReviewRunner", "router", "thread_runner"]

# region Constants and types

_logger = logging.getLogger(__name__)

ReviewRunner = Callable[[Callable[[], None]], None]
"""Runs the review job it is given; the app's runner starts a thread, tests run it at once."""

_REVIEWABLE: tuple[SessionStatus, ...] = ("ended", "review_failed")
_DECISIONS = ("accepted", "rejected")
_SECONDS_PER_MINUTE = 60

router = APIRouter()


@dataclass(frozen=True)
class _MistakeView:
    """A mistake with what the page shows around it: the sentence split at the span and the category name."""

    mistake: Mistake
    before: str
    span: str
    after: str
    span_found: bool
    category_name: str


# endregion

# region Public API


def thread_runner(job: Callable[[], None]) -> None:
    """Run ``job`` on a daemon thread (the app's default review runner)."""
    threading.Thread(target=job, name="fehlerheft-review", daemon=True).start()


@router.post("/sessions/{session_id}/review", name="start_review")
def start_review(request: Request, session_id: int) -> Response:
    """Start the review of an ended (or failed) session in the background.

    Raises:
        Refusal: Another review is running or another session is still active (409).
    """
    store = store_of(request)
    settings = settings_of(request)
    chat_model: ChatModel = request.app.state.chat_model
    with request.app.state.review_lock:
        first_attempt = store.get_session(session_id).status == "ended"
        if store.active_review() is not None:
            msg = "A review is already running. Wait for it to finish."
            raise Refusal(409, msg)
        if store.active_session() is not None:
            msg = "End your current session before you start a review."
            raise Refusal(409, msg)
        store.set_session_status(session_id, "reviewing", expected=_REVIEWABLE)  # a ConflictError answers 409
    if first_attempt:  # a retry has nothing left to delete
        try:
            _finish_audio(request, session_id)
        except Exception:
            _logger.exception("The audio of session %s could not be finished", session_id)
            _fail(store, session_id, "the recordings could not be cleaned up; see the log")
            return _go_to_review(request, session_id)
    runner: ReviewRunner = request.app.state.review_runner
    handover: services.Handover = request.app.state.handover
    try:
        runner(lambda: _run_review(handover, settings, store, chat_model, session_id))
    except Exception:
        _logger.exception("The review of session %s could not be started", session_id)
        _fail(store, session_id, "the review could not be started; see the log")
    return _go_to_review(request, session_id)


@router.get("/sessions/{session_id}/review", response_class=HTMLResponse, name="show_review")
def show_review(request: Request, session_id: int) -> Response:
    """Show the review's progress, its proposed mistakes with accept and reject, or why it failed."""
    store = store_of(request)
    session = store.get_session(session_id)
    items: list[_MistakeView] = []
    duration = ""
    if session.status == "reviewed":
        items = _views(request, store.list_mistakes(session_id))
        duration = _duration(session)
    context = {"session": session, "items": items, "duration": duration}
    return render(request, "_review.html" if is_htmx(request) else "review.html", context)


@router.patch("/mistakes/{mistake_id}", response_class=HTMLResponse, name="decide_mistake")
def decide_mistake(request: Request, mistake_id: int, status: Annotated[str, Form()] = "") -> Response:
    """Accept or reject a mistake (and change the decision later); the store updates the pattern counts.

    Raises:
        Refusal: The decision is not ``accepted`` or ``rejected`` (422).
    """
    if status not in _DECISIONS:
        msg = "Choose accept or reject."
        raise Refusal(422, msg)
    store = store_of(request)
    try:
        updated = store.set_mistake_status(
            mistake_id,
            "accepted" if status == "accepted" else "rejected",
            mastery_threshold=settings_of(request).mastery_threshold,
        )
    except ConflictError as error:
        raise Refusal(409, str(error)) from error
    (item,) = _views(request, [updated])
    return render(request, "_mistake.html", {"item": item})


@router.get("/patterns", response_class=HTMLResponse, name="show_patterns")
def show_patterns(request: Request) -> Response:
    """Show accepted mistakes per category, then every pattern with its counts and whether it is mastered."""
    store = store_of(request)
    names = _category_names(request)
    totals = sorted(
        ((names.get(key, key), count) for key, count in store.category_counts().items()), key=lambda t: (-t[1], t[0])
    )
    patterns = sorted(store.list_patterns(accepted_only=True), key=lambda p: (-p.times_wrong, p.pattern_key))
    rows = [{"pattern": p, "category_name": names.get(p.category_key, p.category_key)} for p in patterns]
    return render(request, "patterns.html", {"totals": totals, "patterns": rows})


# endregion

# region Helpers


def _go_to_review(request: Request, session_id: int) -> Response:
    url = f"/sessions/{session_id}/review"
    if is_htmx(request):
        return Response(status_code=204, headers={"HX-Redirect": url})
    return RedirectResponse(url, status_code=303)


def _run_review(
    handover: services.Handover, settings: Settings, store: Store, chat_model: ChatModel, session_id: int
) -> None:
    """The review job: free the GPU, analyse, store and mark ``reviewed``, or mark ``review_failed`` with a reason."""
    try:
        try:
            handover.before_review()  # stops and joins the warm-up first; here, so the request never waits for it
            result = review.review_session(chat_model, store, settings, session_id)
        finally:
            # Unload the review model before the session turns ``reviewed``: that is what lets a new session start and
            # warm up the live model, and the two must not share VRAM (NFR4).
            handover.after_review()
        store.record_review(session_id, result, mastery_threshold=settings.mastery_threshold)
    except (ModelError, LanguageDataError, StoreError) as error:
        _logger.warning("The review of session %s failed: %s", session_id, error)
        _fail(store, session_id, str(error))
    except Exception:
        _logger.exception("The review of session %s crashed", session_id)
        _fail(store, session_id, "an unexpected error stopped the review; see the log")


def _finish_audio(request: Request, session_id: int) -> None:
    keep = store_of(request).get_profile().keep_audio
    try:
        audio.finish_session(request.app.state.audio_dirs, session_id, keep)
    except OSError:
        _logger.exception("Could not finish the audio of session %s", session_id)
    store_of(request).clear_audio_paths(session_id, keep_learner=keep)


def _fail(store: Store, session_id: int, reason: str) -> None:
    try:
        store.set_session_status(session_id, "review_failed", expected="reviewing", error=reason)
    except StoreError:
        _logger.exception("Could not mark session %s as review_failed", session_id)


def _category_names(request: Request) -> dict[str, str]:
    settings = settings_of(request)
    try:
        return {c.key: c.name for c in load_categories(settings.language, settings.language_override_dir)}
    except LanguageDataError:
        _logger.exception("Cannot load the categories; showing their keys")
        return {}


def _views(request: Request, mistakes: list[Mistake]) -> list[_MistakeView]:
    store = store_of(request)
    names = _category_names(request)
    texts: dict[int, str] = {}
    views = []
    for mistake in mistakes:
        if mistake.turn_id not in texts:
            texts[mistake.turn_id] = store.get_turn(mistake.turn_id).text_final
        sentence = texts[mistake.turn_id]
        start = sentence.find(mistake.original_span)
        found = start >= 0 and bool(mistake.original_span)
        end = start + len(mistake.original_span)
        views.append(
            _MistakeView(
                mistake,
                sentence[:start] if found else sentence,
                mistake.original_span,
                sentence[end:] if found else "",
                found,
                names.get(mistake.category_key, mistake.category_key),
            )
        )
    return views


def _duration(session: Session) -> str:
    if not (session.review_started_at and session.review_ended_at):
        return ""
    seconds = round(
        (
            datetime.fromisoformat(session.review_ended_at) - datetime.fromisoformat(session.review_started_at)
        ).total_seconds()
    )
    minutes, rest = divmod(max(seconds, 0), _SECONDS_PER_MINUTE)
    return f"{minutes} min {rest} s" if minutes else f"{rest} s"


# endregion
