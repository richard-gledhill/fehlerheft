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
from typing import Annotated, Any

from fastapi import APIRouter, Form, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse

from fehlerheft import audio, review, services
from fehlerheft.config import Settings
from fehlerheft.languages import LanguageDataError, load_categories, load_scenarios
from fehlerheft.memory import top_focus_patterns
from fehlerheft.models import ChatModel, ModelError
from fehlerheft.store import ConflictError, Mistake, Session, SessionStatus, Store, StoreError, Turn
from fehlerheft.web.common import Refusal, format_local, is_htmx, render, settings_of, store_of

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
    """A mistake with what its card shows: names, whether it recurs and the corrected sentence split at the span."""

    mistake: Mistake
    category_name: str
    pattern_name: str
    recurring: bool
    span_found: bool
    """Whether the original span is in the learner's sentence."""
    fixed: tuple[tuple[str, bool], ...]
    """The corrected sentence in pieces; the flag marks the corrected span."""


@dataclass(frozen=True)
class _Group:
    """The mistakes of one learner turn, under its sentence."""

    sentence: tuple[tuple[str, bool], ...]
    """The learner's sentence in pieces; the flag marks a span to change."""
    items: list[_MistakeView]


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
    """Show the review's progress, its mistakes grouped by turn with accept and reject, or why it failed."""
    session = store_of(request).get_session(session_id)
    context = _review_context(request, session)
    if not is_htmx(request):
        return render(request, "review.html", context)
    # The poll that finds the review over also brings the sidebar's to-review badge up to date.
    return render(request, "_review.html", context | {"badge_oob": session.status != "reviewing"})


@router.patch("/mistakes/{mistake_id}", response_class=HTMLResponse, name="decide_mistake")
def decide_mistake(request: Request, mistake_id: int, status: Annotated[str, Form()] = "") -> Response:
    """Accept or reject a mistake (and change the decision later); the store updates the pattern counts.

    The response is the mistake's card. The page swaps none of it (its forms must survive, or queued decisions are
    lost) and takes what changed out of band: the card's buttons and decision, the tiles, Finish review, the next
    conversation's focus patterns, the to-review badge and an announcement for screen readers.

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
    context = _review_context(request, store.get_session(store.get_turn(updated.turn_id).session_id))
    group, item = next((g, i) for g in context["groups"] for i in g.items if i.mistake.id == updated.id)
    return render(request, "_decision.html", {**context, "group": group, "item": item, "oob": True})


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


def _review_context(request: Request, session: Session) -> dict[str, Any]:
    """Everything the review page and its out-of-band updates show for a session."""
    store = store_of(request)
    context: dict[str, Any] = {
        "session": session,
        "scenario_title": _scenario_title(request, session),
        "started": format_local(request, session.started_at, with_time=True),
    }
    if session.status != "reviewed":
        return context
    turns = store.list_turns(session.id)
    learner = {t.id: t for t in turns if t.role == "learner"}
    mistakes = store.list_mistakes(session.id)
    recurring = store.patterns_seen_before(session.id)
    proposed = [m for m in mistakes if m.status == "proposed"]
    focus = top_focus_patterns(store, settings_of(request), request.app.state.clock())
    accepted_here = {m.pattern_key for m in mistakes if m.status == "accepted"}
    return context | {
        "duration": _duration(session),
        "groups": _groups(request, learner, mistakes, recurring),
        "turn_count": len(learner),
        "proposed_count": len(proposed),
        "recurring_count": sum(m.pattern_key in recurring for m in proposed),
        "focus": [(p, p.pattern_key in accepted_here - recurring) for p in focus],
        "recordings": _recordings(request, session.id, turns),
    }


def _first_difference(one: str, other: str) -> int:
    """The index of the first character at which the two texts differ."""
    pairs = enumerate(zip(one, other, strict=False))
    return next((i for i, (a, b) in pairs if a != b), min(len(one), len(other)))


def _groups(request: Request, turns: dict[int, Turn], mistakes: list[Mistake], recurring: set[str]) -> list[_Group]:
    names = _category_names(request)
    patterns = {p.pattern_key: p.description_en for p in store_of(request).list_patterns()}
    by_turn: dict[int, list[Mistake]] = {}
    for mistake in mistakes:  # already in turn order
        by_turn.setdefault(mistake.turn_id, []).append(mistake)
    groups = []
    for turn_id, found in by_turn.items():
        sentence = turns[turn_id].text_final
        spans = []
        items = []
        for mistake in found:
            anchor = _first_difference(sentence, mistake.corrected_sentence)
            start = _locate(sentence, mistake.original_span, anchor, mistake)
            if start is not None:
                spans.append((start, start + len(mistake.original_span)))
                anchor = start
            fixed_at = _locate(mistake.corrected_sentence, mistake.corrected_span, anchor)
            fixed = [] if fixed_at is None else [(fixed_at, fixed_at + len(mistake.corrected_span))]
            items.append(
                _MistakeView(
                    mistake,
                    names.get(mistake.category_key, mistake.category_key),
                    patterns.get(mistake.pattern_key, mistake.pattern_key),
                    mistake.pattern_key in recurring,
                    start is not None,
                    _pieces(mistake.corrected_sentence, fixed),
                )
            )
        groups.append(_Group(_pieces(sentence, spans), items))
    return groups


def _locate(text: str, span: str, anchor: int, mistake: Mistake | None = None) -> int | None:
    """Where ``span`` is in ``text``, or ``None``. The same words may occur more than once.

    Given the ``mistake``, an occurrence whose replacement gives its corrected sentence wins; otherwise the one
    nearest to ``anchor``, the place where the sentence and its correction start to differ.
    """
    if not span:
        return None
    starts = [i for i in range(len(text)) if text.startswith(span, i)]
    if not starts:
        return None
    if mistake is not None:
        for i in starts:
            if text[:i] + mistake.corrected_span + text[i + len(span) :] == mistake.corrected_sentence:
                return i
    return min(starts, key=lambda i: max(i - anchor, anchor - i - len(span), 0))


def _pieces(text: str, spans: list[tuple[int, int]]) -> tuple[tuple[str, bool], ...]:
    """Split ``text`` into unmarked and marked pieces; overlapping spans become one."""
    pieces: list[tuple[str, bool]] = []
    done = 0
    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if merged and start < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    for start, end in merged:
        pieces += [(text[done:start], False), (text[start:end], True)]
        done = end
    pieces.append((text[done:], False))
    return tuple(piece for piece in pieces if piece[0])


def _recordings(request: Request, session_id: int, turns: list[Turn]) -> str:
    """What became of the recordings when the review started (FR2.2): ``""`` if nothing was spoken."""
    spoken = [t for t in turns if t.role == "learner" and t.input_mode == "voice"]
    if not spoken:
        return ""
    if any(t.audio_path for t in spoken):
        return "kept"
    # Windows does not delete a file that is still open; the next start of the app tries again.
    return "leftover" if audio.has_recordings(request.app.state.audio_dirs, session_id) else "deleted"


def _scenario_title(request: Request, session: Session) -> str:
    settings = settings_of(request)
    try:
        scenarios = load_scenarios(settings.language, settings.language_override_dir)
    except LanguageDataError:
        _logger.exception("Cannot load the scenarios; leaving out the title")
        return ""
    # A scenario removed from the file since the session started falls back to free chat.
    free = next(s.title for s in scenarios if s.is_free_chat)
    return next((s.title for s in scenarios if s.key == session.scenario_key), free)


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
