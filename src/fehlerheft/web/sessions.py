"""Session routes: start a session, hold a typed conversation, edit turns, ask for help, end (FR1, FR2, FR3.3, FR3.4,
FR9).

The routes are plain blocking functions, so Starlette runs them in its thread pool and a slow model call never blocks
other requests. Pages work without JavaScript (forms post and redirect); HTMX only swaps the conversation in place.
A route that HTMX calls answers with a fragment when the request has the ``HX-Request`` header and with a full page or
a redirect otherwise. A fragment that carries a message the learner must see is sent with ``X-Fragment: 1`` so the
base layout swaps it in even though its status is an error.

Learner turns are edited with ``PATCH /turns/{id}``, which needs HTMX. The review itself is in ``web.reviews``.
``POST /sessions/{id}/turns/{turn_id}/review`` reviews one learner turn while the session runs (FR3.4), if one model
does both roles. "Send and review" posts the turn with ``review`` set, and the returned page asks for the review
itself, so the partner's reply never waits for it.

The conversation's Recasts switch posts to ``/profile/recasts``. Redo (``POST /sessions/{id}/redo``) removes the
last exchange; ``web.in_flight`` keeps it apart from turns, retries and help that are still being answered.
"""

from __future__ import annotations

import contextlib
import logging
from datetime import datetime, timedelta
from typing import Annotated, BinaryIO

from fastapi import APIRouter, File, Form, Request, Response, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse

from fehlerheft import audio, memory, review, services, speech, tutor
from fehlerheft.languages import LEVELS, LanguageDataError, Scenario, Voice, load_scenarios, load_voices
from fehlerheft.models import ModelError, Synthesis
from fehlerheft.store import ConflictError, Mistake, Pattern, Session, Store, StoreError, Turn
from fehlerheft.web.common import FRAGMENT_HEADER, Refusal, format_local, is_htmx, render, settings_of, store_of
from fehlerheft.web.in_flight import InFlightRoute
from fehlerheft.web.media import timing_summary
from fehlerheft.web.reviews import turn_reviews

__all__ = [
    "MAX_TURN_CHARS",
    "SLOW_LENGTH_SCALE",
    "router",
    "scenarios_of",
    "session_voice",
    "voice_choices",
    "voices_of",
]

# region Constants and types

_logger = logging.getLogger(__name__)

MAX_TURN_CHARS = 1000
"""The longest typed turn, in characters; a longer one is rejected with a message."""

_NOT_HEARD = "Nothing was heard, try again or type your turn."
_SNIFF_BYTES = 12
_SPEAKABLE = ("active", "ended")  # the statuses whose work folder exists; a review deletes it
SLOW_LENGTH_SCALE = 1.5
"""Piper ``length_scale`` for "Repeat more slowly"; about 1.4 times longer speech on the owner's machine."""
_EDITABLE = ("active", "ended", "review_failed")

router = APIRouter()
_in_flight = APIRouter(route_class=InFlightRoute)  # the routes that make turns or audio, which Redo must wait for


# endregion

# region Public API


def scenarios_of(request: Request) -> list[Scenario]:
    """Load the scenario list, free chat first; an unreadable file answers 500 with a message."""
    settings = settings_of(request)
    try:
        return load_scenarios(settings.language, settings.language_override_dir)
    except LanguageDataError as error:
        _logger.exception("Cannot load the scenarios")
        msg = f"The scenario list could not be read: {error}"
        raise Refusal(500, msg) from error


def voices_of(request: Request) -> list[Voice]:
    """Load the offered partner voices; an unreadable file answers 500 with a message."""
    settings = settings_of(request)
    try:
        return load_voices(settings.language, settings.language_override_dir)
    except LanguageDataError as error:
        _logger.exception("Cannot load the voices")
        msg = f"The voice list could not be read: {error}"
        raise Refusal(500, msg) from error


def voice_choices(request: Request) -> dict[str, str]:
    """The voices the learner can choose, name to label: the installed offered ones and ``tts_voice`` (FR7).

    ``tts_voice`` is offered even if its files are not in ``voice_dir`` (a server started elsewhere may have it).
    """
    settings = settings_of(request)
    voice_dir = settings.voice_dir or settings.data_dir / "voices"
    choices = {
        v.name: f"{v.label} ({v.gender})"
        for v in voices_of(request)
        if v.name == settings.tts_voice or services.voice_installed(voice_dir, v.name)
    }
    if settings.tts_voice not in choices:
        choices = {settings.tts_voice: settings.tts_voice, **choices}
    return choices


def session_voice(request: Request) -> str | None:
    """The voice the learner chose, or ``None`` for ``tts_voice``: nothing chosen, or no longer installed.

    An unreadable voices file also gives ``None``: a reply that is already stored is still spoken.
    """
    chosen = store_of(request).get_profile().voice
    if chosen is None:
        return None
    try:
        return chosen if chosen in voice_choices(request) else None
    except Refusal:  # voices_of has logged why
        return None


@router.post("/sessions", name="start_session")
def start_session(
    request: Request,
    level: Annotated[str, Form()],
    scenario: Annotated[str, Form()] = "",
    recasts: Annotated[bool, Form()] = False,
    keep_audio: Annotated[bool, Form()] = False,
    voice: Annotated[str | None, Form()] = None,
) -> Response:
    """Save level, recasts, keep-audio and the voice (if posted) to the profile, start a session and store the partner's opening line as turn 0.

    An active session is continued instead. If the model cannot answer, the session is still created and its page
    offers to try the opening line again.

    A plain form post is answered with a redirect to the session page. The start form also sends it with HTMX, which
    swaps the session page in without leaving the page, so the learner's click still counts as a user gesture and the
    browser lets the opening line play by itself (a full page load loses the gesture, and Firefox then refuses).
    """
    store = store_of(request)
    with contextlib.ExitStack() as held:  # in flight until the opening line is stored, so nothing deletes the session
        with request.app.state.review_lock:  # a review cannot start between the check and the new session
            if (active := store.active_session()) is not None:
                return _open_session(request, active.id, autoplay=False)
            if store.active_review() is not None:
                msg = "A review is still running. Start a new session when it has finished."
                raise Refusal(409, msg)
            if level not in LEVELS:
                msg = f"Choose a level: {', '.join(LEVELS)}."
                raise Refusal(422, msg)
            chosen = _scenario(request, scenario)
            if voice is not None and voice not in voice_choices(request):
                msg = "Choose one of the listed voices."
                raise Refusal(422, msg)
            store.update_profile(level=level, recasts_enabled=recasts, keep_audio=keep_audio)
            if voice is not None:  # tts_voice is stored as NULL, so a later change of the setting still takes effect
                store.set_voice(None if voice == settings_of(request).tts_voice else voice)
            session = store.start_session(
                level=level, scenario_key=chosen.key, live_model=settings_of(request).live_model
            )
            held.enter_context(request.app.state.in_flight.working(session.id))
        focus = memory.top_focus_patterns(store, settings_of(request), request.app.state.clock())
        store.set_session_focus(session.id, [p.pattern_key for p in focus])
        request.app.state.handover.start_warm_up(lambda: store.get_session(session.id).status == "active")
        _answer(request, session)  # a failure shows on the session page, which offers a retry
        return _open_session(request, session.id, autoplay=True)


@router.get("/sessions/{session_id}", response_class=HTMLResponse, name="show_session")
def show_session(request: Request, session_id: int) -> Response:
    """Show the conversation; its learner turns are editable while the session allows edits."""
    return _session_page(request, session_id)


@_in_flight.post("/sessions/{session_id}/turns", name="add_turn")
def add_turn(
    request: Request,
    session_id: int,
    text: Annotated[str, Form()] = "",
    audio_file: Annotated[UploadFile | None, File(alias="audio")] = None,
    review_after: Annotated[str, Form(alias="review")] = "",
) -> Response:
    """Store a typed or spoken learner turn and the partner's reply; a model error keeps the turn and offers a retry.

    A spoken turn is a recording in the multipart field ``audio``: it is saved, transcribed, and the transcript is the
    turn's heard and final text. Sending both ``text`` and ``audio`` answers 422.

    ``review`` (typed turns, HTMX) asks for the turn's review once the partner has answered: the returned fragment
    requests it (FR3.4).
    """
    store = store_of(request)
    session = _active(request, session_id)
    if audio_file is not None and text.strip():
        msg = "Send either text or a recording, not both."
        raise Refusal(422, msg)
    if audio_file is not None:
        failure = _store_voice_turn(request, session, audio_file.file)
        if failure is not None:
            return failure
        answer_error, notice = _answer(request, session)
        return _after_change(request, session_id, error=answer_error, notice=notice)
    cleaned = text.strip()
    if problem := _turn_problem(cleaned):
        return _session_page(request, session_id, error=problem, status=422, draft=text)
    added = store.add_turn(session.id, role="learner", text=cleaned, input_mode="typed")  # a ConflictError answers 409
    answer_error, notice = _answer(request, session)
    wanted = review_after and answer_error is None and is_htmx(request) and _review_offered(request, session)
    return _after_change(
        request, session_id, error=answer_error, notice=notice, auto_review=added.id if wanted else None
    )


@_in_flight.post("/sessions/{session_id}/reply", name="retry_reply")
def retry_reply(request: Request, session_id: int) -> Response:
    """Ask the partner again for the opening line or the reply to the learner's last turn."""
    session = _active(request, session_id)
    error, notice = _answer(request, session)
    return _after_change(request, session_id, error=error, notice=notice)


@router.patch("/turns/{turn_id}", response_class=HTMLResponse, name="edit_turn")
def edit_turn(
    request: Request, turn_id: int, text: Annotated[str, Form()] = "", created: Annotated[str, Form()] = ""
) -> Response:
    """Change what a learner turn says for the review; the partner never replies to an edit.

    ``created`` is the stamp of the turn the form was drawn for, and is required. An empty or too long text answers 422
    and a turn that cannot be edited answers 409, both with the turn's fragment and a message.

    Raises:
        Refusal: ``created`` is missing (422), or the turn under this id is not the one the form was drawn for,
            because of a Redo (409).
    """
    store = store_of(request)
    turn = store.get_turn(turn_id)
    if not created:
        msg = "That request did not say which turn to change, so nothing was saved. Reload the page."
        raise Refusal(422, msg)
    if created != turn.stamp:
        msg = "That turn was removed with Redo, so your change was not saved. Reload the page."
        raise Refusal(409, msg)
    session = store.get_session(turn.session_id)
    cleaned = text.strip()
    if problem := _turn_problem(cleaned):
        return _turn_fragment(request, session, turn, status=422, turn_error=problem)
    try:
        updated = store.edit_turn_text(
            turn_id, cleaned, stamp=created, mastery_threshold=settings_of(request).mastery_threshold
        )
    except ConflictError as error:
        session = store.get_session(turn.session_id)  # it may be what moved on
        return _turn_fragment(request, session, turn, status=409, editable=False, active=False, turn_error=str(error))
    return _turn_fragment(request, session, updated, saved=True)


@_in_flight.post("/sessions/{session_id}/turns/{turn_id}/review", name="review_turn")
def review_turn_now(request: Request, session_id: int, turn_id: int, created: Annotated[str, Form()] = "") -> Response:
    """Review one learner turn while the session runs (FR3.4) and show what was found under it.

    A turn already reviewed is shown as it is, without a model call. A model failure is shown under the turn, which
    can be asked for again. HTMX gets the turn's fragment; a plain post is redirected to the session page.

    Raises:
        Refusal: ``created`` is missing (422); there is no such turn in this session (404); or the turn under this id
            is not the one the form was drawn for, two models are configured, the session is not active or the turn is
            the partner's (409).
    """
    store = store_of(request)
    settings = settings_of(request)
    turn = _turn_to_review(request, session_id, turn_id, created)
    if turn.reviewed_at is None:
        try:
            result = review.review_stored_turn(
                request.app.state.chat_model,
                store,
                settings,
                session_id,
                turn_id,
                keep_alive=settings.live_keep_alive,
            )
            store.record_turn_review(turn_id, result, stamp=created, text=turn.text_final)
        except (ModelError, LanguageDataError, StoreError) as error:
            current = store.get_turn(turn_id)
            if current.reviewed_at is None:  # else another request reviewed it first: show that
                _logger.warning("The review of turn %s in session %s failed: %s", turn.idx, session_id, error)
                return _review_failure(request, session_id, current, f"The turn could not be reviewed: {error}")
    if not is_htmx(request):
        return _see_session(session_id)
    return _turn_fragment(request, store.get_session(session_id), store.get_turn(turn_id))


@_in_flight.post("/sessions/{session_id}/help/{kind}", response_class=HTMLResponse, name="help")
def help_command(request: Request, session_id: int, kind: str) -> Response:
    """Answer a help command about the partner's last reply; the answer is shown inline and is not a turn."""
    if kind not in tutor.HELP_KINDS:
        msg = f"There is no help command {kind!r}."
        raise Refusal(404, msg)
    session = _active(request, session_id)
    partner = [t for t in store_of(request).list_turns(session.id) if t.role == "partner"]
    if not partner:
        return _session_page(request, session_id, error="There is no reply to help with yet.", status=409)
    last = partner[-1]
    if kind == "slower":
        return _help_slower(request, session, last)
    try:
        answer = tutor.help_reply(
            request.app.state.chat_model, settings_of(request), session, kind, last.text_final
        ).text
    except ModelError as error:
        _logger.warning("Help %s failed in session %s: %s", kind, session_id, error)
        return _session_page(request, session_id, error=f"The help could not be written: {error}", status=502)
    if kind == "simpler":  # German, so it is spoken as well as shown; the voice failing leaves the text
        _name, problem = _speak_variant(request, session, last, answer, "simpler")
        return _session_page(
            request,
            session_id,
            help_text=answer,
            help_kind=kind,
            notice=problem,
            help_audio=(last, "simpler") if problem is None else None,
        )
    return _session_page(request, session_id, help_text=answer, help_kind=kind)


@router.post("/sessions/{session_id}/redo", name="redo_turn")
def redo_turn(request: Request, session_id: int, turn: Annotated[str, Form()] = "") -> Response:
    """Remove the learner's last turn and the partner's reply to it, so the learner can say it again (FR2).

    ``turn`` is the stamp of the learner turn the page shows as last. It is required, and if another turn is last now,
    nothing is removed, so a request sent twice cannot remove two exchanges.
    The store commits before any file is deleted: a failure in between leaves a stray file, never a turn without its
    audio. A typed turn's text comes back in the composer.
    """
    _active(request, session_id)
    if not turn:
        msg = "That request did not say which turn to redo, so nothing was removed. Reload the page."
        raise Refusal(422, msg)
    with request.app.state.in_flight.redoing(session_id):
        removed = store_of(request).delete_last_exchange(
            session_id, stamp=turn, mastery_threshold=settings_of(request).mastery_threshold
        )
        audio.delete_turn_audio(request.app.state.audio_dirs, session_id, removed)
    draft = removed[0].text_final if removed[0].input_mode == "typed" else ""
    return _session_page(request, session_id, draft=draft, autoplay=False)


@router.post("/profile/recasts", name="set_recasts")
def set_recasts(request: Request, recasts: Annotated[bool, Form()]) -> Response:
    """Turn recasts on or off (FR3.3); the partner's next reply uses the new setting."""
    store_of(request).update_profile(recasts_enabled=recasts)
    return Response(status_code=204)


@router.post("/sessions/{session_id}/end", name="end_session")
def end_session(request: Request, session_id: int) -> Response:
    """End the session and show its transcript for last edits (the review starts from there)."""
    store_of(request).end_session(session_id)
    return _see_session(session_id)


router.include_router(_in_flight)

# endregion

# region Helpers


def _see_session(session_id: int) -> Response:
    return RedirectResponse(f"/sessions/{session_id}", status_code=303)


def _open_session(request: Request, session_id: int, *, autoplay: bool) -> Response:
    """Redirect to the session page, or (HTMX) answer with the whole page and tell the browser its new address."""
    if not is_htmx(request):
        return _see_session(session_id)
    page = _session_page(request, session_id, autoplay=autoplay, full_page=True)
    page.headers["HX-Push-Url"] = f"/sessions/{session_id}"
    return page


def _store_voice_turn(request: Request, session: Session, upload: BinaryIO) -> Response | None:
    """Save and transcribe a recording and store the learner turn; return an error response, or ``None`` on success."""
    transcriber = request.app.state.transcriber
    if transcriber is None:
        msg = "Voice input is not available. Type your turn instead."
        raise Refusal(503, msg)
    dirs: audio.AudioDirs = request.app.state.audio_dirs
    try:
        audio.sniff(upload.read(_SNIFF_BYTES))
    except audio.AudioError as error:
        msg = "That file is not a supported audio type. Type your turn instead."
        raise Refusal(415, msg) from error
    upload.seek(0)
    try:
        name = audio.save_upload(upload, dirs, session.id)
    except audio.AudioError as error:
        msg = "That recording is too large."
        raise Refusal(413, msg) from error
    path = audio.path_for(dirs, session, name)
    try:
        heard = transcriber.transcribe(path)
    except ModelError as error:
        path.unlink(missing_ok=True)
        _logger.warning("Speech-to-text failed in session %s: %s", session.id, error)
        return _session_page(request, session.id, error=f"{_NOT_HEARD} ({error})", status=502)
    text = heard.text.strip()
    problem = _turn_problem(text) if text else _NOT_HEARD
    if problem is not None:
        path.unlink(missing_ok=True)
        return _session_page(request, session.id, error=problem, status=422)
    try:
        store_of(request).add_turn(
            session.id,
            role="learner",
            text=text,
            input_mode="voice",
            audio_path=name,
            stt_ms=round(heard.elapsed_ms),
        )
    except ConflictError:
        path.unlink(missing_ok=True)
        raise
    return None


def _scenario(request: Request, key: str) -> Scenario:
    for scenario in scenarios_of(request):
        if (scenario.key or "") == key:
            return scenario
    msg = "Choose one of the listed scenarios."
    raise Refusal(422, msg)


def _active(request: Request, session_id: int) -> Session:
    session = store_of(request).get_session(session_id)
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


def _answer(request: Request, session: Session) -> tuple[str | None, str | None]:
    """Store and speak the partner's opening line or reply to the last learner turn.

    Returns:
        ``(error, notice)``: ``error`` says the model failed or the line was dropped (nothing was stored); ``notice``
        says the line is stored as text only because the voice failed.
    """
    store = store_of(request)
    turns = store.list_turns(session.id)
    if turns and turns[-1].role == "partner":
        msg = "The partner has already answered."
        raise Refusal(409, msg)
    scenario = _scenario_of(request, session)
    profile = store.get_profile()
    focus = _focus_patterns(store, session.id)
    prompt = tutor.build_system_prompt(session.level, scenario, profile.recasts_enabled, focus)
    settings = settings_of(request)
    chat_model = request.app.state.chat_model
    try:
        if turns:
            partner = tutor.reply(chat_model, settings, session, turns, prompt)
        else:
            partner = tutor.opening_line(chat_model, settings, session, prompt)
    except ModelError as error:
        _logger.warning("The partner could not answer in session %s: %s", session.id, error)
        return f"The partner could not answer: {error}", None
    try:
        stored = store.add_turn(
            session.id,
            role="partner",
            text=partner.text,
            llm_ms=partner.llm_ms,
            expected_last_role="learner" if turns else "none",
        )
    except ConflictError as error:
        _logger.warning("The partner's line was dropped in session %s: %s", session.id, error)
        return str(error), None
    notice = _speak(request, stored)
    if turns and turns[-1].input_mode == "voice":
        spoken = store.get_turn(stored.id)
        _logger.info(
            "Voice turn in session %s: stt_ms=%s llm_ms=%s tts_ms=%s",
            session.id,
            turns[-1].stt_ms,
            spoken.llm_ms,
            spoken.tts_ms,
        )
    return None, notice


def _speak(request: Request, turn: Turn) -> str | None:
    """Synthesize a stored partner turn; return a message when the voice failed (the text reply stays either way)."""
    if request.app.state.synthesizer is None:
        return None
    try:
        synthesis = _synthesize(request, turn.spoken_text or turn.text_final)
        name = _save_reply(request, turn, synthesis.audio, None)
    except (ModelError, audio.AudioError, OSError) as error:
        _logger.warning("The partner's line in session %s could not be spoken: %s", turn.session_id, error)
        return f"The voice is not available: {error}"
    if name is not None and not store_of(request).set_turn_audio(turn.id, name, round(synthesis.elapsed_ms)):
        _discard_reply(request, turn, name)  # a review started while the voice was working
    return None


def _synthesize(request: Request, text: str, length_scale: float = 1.0) -> Synthesis:
    """Speak ``text`` with the partner voice, and its marked English with ``english_voice`` if that is installed."""
    settings = settings_of(request)
    voice_dir = settings.voice_dir or settings.data_dir / "voices"
    english = settings.english_voice if services.voice_installed(voice_dir, settings.english_voice) else None
    return speech.speak(
        request.app.state.synthesizer,
        text,
        voice=session_voice(request),
        english_voice=english,
        length_scale=length_scale,
    )


def _save_reply(request: Request, turn: Turn, wav: bytes, variant: str | None) -> str | None:
    """Save synthesized speech unless the session has moved on; return the file name, or ``None`` if it was dropped.

    Synthesis can finish after the review has started, which deletes the session's work folder. Saving then would
    recreate it, so the status is checked twice. Before the write it only avoids needless work. After the write it is
    the only guard on the help-variant path; on the ``_speak`` path ``set_turn_audio`` is the atomic guard.
    """
    if store_of(request).get_session(turn.session_id).status not in _SPEAKABLE:
        _logger.info("Dropped audio for turn %s: session %s no longer takes audio", turn.id, turn.session_id)
        return None
    name = audio.save_reply(request.app.state.audio_dirs, turn.session_id, turn.id, wav, variant)
    if store_of(request).get_session(turn.session_id).status not in _SPEAKABLE:  # a review began during the write
        _discard_reply(request, turn, name)
        return None
    return name


def _discard_reply(request: Request, turn: Turn, name: str) -> None:
    """Delete a reply file written just as its session moved on, and its session folder if that leaves it empty."""
    dirs: audio.AudioDirs = request.app.state.audio_dirs
    audio.discard_reply(dirs, turn.session_id, name)
    with contextlib.suppress(OSError):  # not empty, or already gone
        (dirs.work / f"session-{turn.session_id}").rmdir()


def _speak_variant(
    request: Request, session: Session, turn: Turn, text: str, variant: str, length_scale: float = 1.0
) -> tuple[str | None, str | None]:
    """Synthesize help audio for a partner turn into its ``variant`` file.

    Returns:
        ``(name, problem)``: ``problem`` is the message when the voice failed or is off; ``name`` is ``None`` then,
        and also when the session ended its audio while the voice was working.
    """
    if request.app.state.synthesizer is None:
        return None, "Voice replies are not available."
    try:
        synthesis = _synthesize(request, text, length_scale)
        name = _save_reply(request, turn, synthesis.audio, variant)
    except (ModelError, audio.AudioError, OSError) as error:
        _logger.warning("Help audio in session %s could not be made: %s", session.id, error)
        return None, f"The voice is not available: {error}"
    if name is None:
        return None, "The session has moved on, so the audio was not saved."
    return name, None


def _help_slower(request: Request, session: Session, turn: Turn) -> Response:
    """Say the partner's last reply again at ``SLOW_LENGTH_SCALE``; the file is made once and reused. No model call."""
    dirs: audio.AudioDirs = request.app.state.audio_dirs
    cached = audio.path_for(dirs, session, f"reply-{turn.id}-slow.wav")
    if not audio.is_newer_than(cached, turn.created_at):  # an older one is left over from a turn Redo removed
        _name, problem = _speak_variant(
            request, session, turn, turn.spoken_text or turn.text_final, "slow", SLOW_LENGTH_SCALE
        )
        if problem is not None:
            return _session_page(request, session.id, error=problem, status=502)
    return _session_page(request, session.id, help_kind="slower", help_audio=(turn, "slow"))


def _scenario_of(request: Request, session: Session) -> Scenario:
    for scenario in scenarios_of(request):
        if scenario.key == session.scenario_key:
            return scenario
    # The scenario file was edited after the session started: fall back to free chat rather than lose the session.
    return next(s for s in scenarios_of(request) if s.is_free_chat)


def _turn_to_review(request: Request, session_id: int, turn_id: int, created: str) -> Turn:
    """The turn a review was asked for, if it may be reviewed now; see :func:`review_turn_now` for the refusals."""
    store = store_of(request)
    session = store.get_session(session_id)
    turn = store.get_turn(turn_id)
    if turn.session_id != session_id:
        msg = "That turn is not part of this session."
        raise Refusal(404, msg)
    if not created:
        msg = "That request did not say which turn to review. Reload the page."
        raise Refusal(422, msg)
    settings = settings_of(request)
    if created != turn.stamp:
        msg = "That turn was removed with Redo, so it was not reviewed. Reload the page."
    elif settings.review_model != settings.live_model:
        msg = "A turn can only be reviewed during the session when one model does both jobs."
    elif session.status != "active":
        msg = "This session has ended. Start its review instead."
    elif turn.role != "learner":
        msg = "Only your own turns can be reviewed."
    else:
        return turn
    raise Refusal(409, msg)


def _after_change(
    request: Request, session_id: int, *, error: str | None, notice: str | None = None, auto_review: int | None = None
) -> Response:
    if is_htmx(request) or error or notice:
        return _session_page(
            request,
            session_id,
            error=error,
            notice=notice,
            status=502 if error else 200,
            autoplay=True,
            auto_review=auto_review,
        )
    return _see_session(session_id)


def _review_offered(request: Request, session: Session) -> bool:
    """Whether turns can be reviewed now: the session runs and one model does both jobs (NFR4)."""
    settings = settings_of(request)
    return session.status == "active" and settings.review_model == settings.live_model


def _turn_context(request: Request, session: Session, turns: list[Turn]) -> dict[str, object]:
    """What ``_turn.html`` needs about its session, for the whole conversation and for one turn."""
    editable = session.status in _EDITABLE
    return {
        "editable": editable,
        "active": session.status == "active",
        "offer_review": _review_offered(request, session),
        # From the session's review on, the review page shows them.
        "turn_reviews": turn_reviews(request, session.id, turns) if editable else {},
    }


def _turn_fragment(request: Request, session: Session, turn: Turn, *, status: int = 200, **extra: object) -> Response:
    """One turn's bubble; a fragment with an error status is still swapped in."""
    context = {**_turn_context(request, session, [turn]), "turn": turn, **extra}
    headers = FRAGMENT_HEADER if status >= 400 else None
    return render(request, "_turn.html", context, status, headers=headers)


def _review_failure(request: Request, session_id: int, turn: Turn, message: str) -> Response:
    if not is_htmx(request):
        return _session_page(request, session_id, error=message, status=502)
    session = store_of(request).get_session(session_id)
    return _turn_fragment(request, session, turn, status=502, turn_review_error=message)


def _session_page(
    request: Request,
    session_id: int,
    *,
    error: str | None = None,
    notice: str | None = None,
    autoplay: bool | None = None,
    status: int = 200,
    draft: str = "",
    help_text: str | None = None,
    help_kind: str | None = None,
    help_audio: tuple[Turn, str] | None = None,
    full_page: bool = False,
    auto_review: int | None = None,
) -> Response:
    store = store_of(request)
    session = store.get_session(session_id)
    turns = store.list_turns(session_id)
    if autoplay is None:  # only a full page load (never a fragment or an error response) plays the opening line
        autoplay = request.method == "GET" and not is_htmx(request) and len(turns) == 1
    context = {
        "session": session,
        "turns": turns,
        **_turn_context(request, session, turns),
        "auto_review": auto_review,
        "scenario": _scenario_of(request, session),
        "pending": _pending(turns) if session.status == "active" else False,
        "error": error,
        "notice": notice,
        "profile": store.get_profile(),
        "autoplay_turn": _newest_partner_turn(turns) if autoplay and session.status == "active" else None,
        "draft": draft,
        "redo_turn": next((t for t in reversed(turns) if t.role == "learner"), None),
        "help_text": help_text,
        "help_kind": help_kind,
        "help_audio": help_audio,
        "help_kinds": tutor.HELP_KINDS,
        "timing": timing_summary(turns, session),
        "max_chars": MAX_TURN_CHARS,
        "max_recording_seconds": settings_of(request).max_recording_seconds,
    }
    if is_htmx(request) and not full_page:
        headers = FRAGMENT_HEADER if error else None
        return render(request, "_conversation.html", context, status, headers=headers)
    return render(request, "session.html", {**context, **_page_context(request, session)}, status)


def _page_context(request: Request, session: Session) -> dict[str, object]:
    """What only the whole page shows: the header's times and the side panel's focus patterns."""
    store = store_of(request)
    patterns = _focus_patterns(store, session.id)
    latest: dict[str, Mistake] = store.latest_accepted_mistakes(p.pattern_key for p in patterns)
    started = datetime.fromisoformat(session.started_at)
    ended = None if session.ended_at is None else datetime.fromisoformat(session.ended_at)
    return {
        "focus": [(p, latest.get(p.pattern_key)) for p in patterns],
        "started": format_local(request, started, with_time=True),
        "started_ms": round(started.timestamp() * 1000),
        "ended_ms": None if ended is None else round(ended.timestamp() * 1000),
        "elapsed": _duration((ended or request.app.state.clock()) - started),
    }


def _focus_patterns(store: Store, session_id: int) -> list[Pattern]:
    return [p for p in (store.get_pattern(k) for k in store.session_focus(session_id)) if p is not None]


def _duration(elapsed: timedelta) -> str:
    """``04:12``, or ``1:04:12`` from an hour on; ptt.js counts on in the same form."""
    minutes, seconds = divmod(max(0, int(elapsed.total_seconds())), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes:02}:{seconds:02}"


def _newest_partner_turn(turns: list[Turn]) -> int | None:
    """The id of the partner turn to play on its own: the last turn, when it is the partner's and has audio."""
    if turns and turns[-1].role == "partner" and turns[-1].audio_path:
        return turns[-1].id
    return None


def _pending(turns: list[Turn]) -> bool:
    """Whether the partner owes the learner a line (no opening yet, or the last turn is the learner's)."""
    return not turns or turns[-1].role == "learner"


# endregion
