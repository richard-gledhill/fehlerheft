"""Deleting a session: the confirmation page and the deletion itself (FR4, NFR1, NFR8; RFC-002).

``GET /sessions/{id}/delete`` says what will go and asks whether to keep the session's part of the pattern counts;
``POST`` deletes it. Both work without JavaScript. An active
session is refused, and every session while a review is running.

The audio is deleted before the rows: SQLite can give a deleted id to the next session, so no file may outlive its row.
A file that cannot be deleted keeps the session listed, to be tried again.
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Form, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse

from fehlerheft import audio
from fehlerheft.store import SessionUses
from fehlerheft.web.common import Refusal, format_local, render, scenario_title, settings_of, store_of
from fehlerheft.web.sessions import scenarios_of

__all__ = ["router"]

_logger = logging.getLogger(__name__)

router = APIRouter()
_COUNTS = ("keep", "remove")


@router.get("/sessions/{session_id}/delete", response_class=HTMLResponse, name="confirm_delete")
def confirm_delete(request: Request, session_id: int) -> Response:
    """Show what deleting the session removes, with the buttons to do it or not."""
    store = store_of(request)
    session = store.deletable_session(session_id)
    turns = store.list_turns(session_id)
    titles = {s.key: s.title for s in scenarios_of(request)}
    recorded = any(t.role == "learner" and t.audio_path for t in turns)
    context = {
        "session": session,
        "started": format_local(request, session.started_at, with_time=True),
        "scenario": scenario_title(titles, session.scenario_key),
        "turn_count": len(turns),
        "uses": store.session_uses(session_id),
        "recordings": recorded or audio.has_recordings(request.app.state.audio_dirs, session_id),
    }
    return render(request, "delete.html", context)


@router.post("/sessions/{session_id}/delete", name="delete_session")
def delete_session(
    request: Request, session_id: int, stamp: Annotated[str, Form()] = "", counts: Annotated[str, Form()] = ""
) -> Response:
    """Delete the session's audio and then the session, and go to Home.

    ``stamp`` is the start time of the session the confirmation page showed. It is required, and if the id belongs to
    another session now, nothing is deleted. ``counts`` is the learner's answer, ``keep`` or ``remove``, to what happens
    to the session's part of the pattern counts. It is only needed when there is one.

    Raises:
        Refusal: No ``stamp``, or no answer about the counts (422), a request is in flight, or a file of its audio cannot be deleted (409).
    """
    store = store_of(request)
    if not stamp:
        msg = "That request did not say which session to delete, so nothing was deleted. Reload the page."
        raise Refusal(422, msg)
    store.deletable_session(session_id, stamp=stamp)  # an unknown session is a 404, not a busy one
    # The lock is released last: a new session, which takes it too, can get this id and must not find it held.
    with request.app.state.review_lock, request.app.state.in_flight.deleting(session_id):
        # Checked again where no review can start, so a refused request deletes no audio.
        store.deletable_session(session_id, stamp=stamp)
        if counts not in _COUNTS and store.session_uses(session_id) != SessionUses(0, 0):
            msg = "Choose whether to keep or remove this session's pattern counts. Nothing was deleted."
            raise Refusal(422, msg)
        try:
            audio.delete_session_audio(request.app.state.audio_dirs, session_id)
        except OSError as error:
            _logger.warning("Could not delete the audio of session %d: %s", session_id, error)
            msg = "A recording of this session is in use, so the session was not deleted. Try again."
            raise Refusal(409, msg) from error
        store.delete_session(
            session_id,
            keep_counts=counts == "keep",
            stamp=stamp,
            mastery_threshold=settings_of(request).mastery_threshold,
        )
    _logger.info("Deleted session %d", session_id)
    return RedirectResponse("/", status_code=303)
