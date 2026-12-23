"""Media routes: replay a turn's audio, save the playback speed and store reply times (FR1.5, FR2.2, NFR1, NFR3).

Only a file the ``audio`` module resolves for the turn's own session is served: the name comes from the database, and
``audio.path_for`` checks its shape and that it stays inside the session's folder.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Annotated

from fastapi import APIRouter, Form, Request, Response
from fastapi.responses import FileResponse

from fehlerheft import audio
from fehlerheft.web.common import Refusal, store_of

if TYPE_CHECKING:
    from collections.abc import Sequence

    from fehlerheft.store import Session, Turn

__all__ = [
    "END_TO_END_TARGET_MS",
    "MAX_REPLY_MS",
    "REVIEW_TARGET_MS",
    "StageTiming",
    "TimingSummary",
    "router",
    "timing_summary",
]

# region Constants and types

_MEDIA_TYPES = {".webm": "audio/webm", ".ogg": "audio/ogg", ".mp4": "audio/mp4", ".wav": "audio/wav"}
_VARIANTS = ("slow", "simpler")
_NOT_FOUND = "There is no recording for this turn."

router = APIRouter()

MIN_PLAYBACK_SPEED = 0.5
MAX_PLAYBACK_SPEED = 1.5

MAX_REPLY_MS = 120_000
"""The longest accepted browser-measured reply time (two minutes); a longer one is a stalled tab, not a measurement."""
END_TO_END_TARGET_MS = 3000
"""NFR3: the median time from releasing push-to-talk to the start of the spoken reply."""
REVIEW_TARGET_MS = 120_000
"""NFR5: the time to review one session."""


@dataclass(frozen=True)
class StageTiming:
    """The median and maximum of one stage over the voice turns that have it, in milliseconds."""

    count: int
    median_ms: float
    max_ms: int


@dataclass(frozen=True)
class TimingSummary:
    """What the Timing section of a session shows (SPEC.md §8); ``None`` stages have no measurement yet."""

    voice_turns: int
    stt: StageTiming | None
    llm: StageTiming | None
    tts: StageTiming | None
    end_to_end: StageTiming | None
    unexplained: StageTiming | None
    """End to end minus the three server stages (upload, decode, playback start), over replies with all four."""
    end_to_end_over_target: bool
    review_ms: int | None
    review_over_target: bool


# endregion

# region Public API


def timing_summary(turns: Sequence[Turn], session: Session) -> TimingSummary:
    """Summarise a session's latency against the NFR3 (3 s) and NFR5 (2 min) targets.

    STT time comes from spoken learner turns, LLM, TTS and end-to-end time from the partner turns that answered one.
    The unexplained remainder is end to end minus the three stages, for replies that have all four.

    Args:
        turns: The session's turns in order.
        session: The session; its review start and end give the review duration.

    Returns:
        The summary; a stage without a measurement is ``None``.
    """
    voice = [t for t in turns if t.role == "learner" and t.input_mode == "voice"]
    pairs = [
        (turns[i - 1], turns[i]) for i in range(1, len(turns)) if turns[i].role == "partner" and turns[i - 1] in voice
    ]
    replies = [reply for _heard, reply in pairs]
    remainders = [
        reply.reply_ms - heard.stt_ms - reply.llm_ms - reply.tts_ms
        for heard, reply in pairs
        if reply.reply_ms is not None
        and heard.stt_ms is not None
        and reply.llm_ms is not None
        and reply.tts_ms is not None
    ]
    end_to_end = _stage([t.reply_ms for t in replies])
    review_ms = _review_ms(session)
    return TimingSummary(
        voice_turns=len(voice),
        stt=_stage([t.stt_ms for t in voice]),
        llm=_stage([t.llm_ms for t in replies]),
        tts=_stage([t.tts_ms for t in replies]),
        end_to_end=end_to_end,
        unexplained=_stage(remainders),
        end_to_end_over_target=end_to_end is not None and end_to_end.median_ms > END_TO_END_TARGET_MS,
        review_ms=review_ms,
        review_over_target=review_ms is not None and review_ms > REVIEW_TARGET_MS,
    )


@router.api_route("/turns/{turn_id}/audio", methods=["GET", "HEAD"], name="turn_audio")
def turn_audio(request: Request, turn_id: int, variant: str | None = None, v: str | None = None) -> Response:
    """Serve the turn's own audio file with an explicit media type, ``nosniff`` and a same-origin resource policy.

    The file is served with ``Accept-Ranges`` and answers a ``Range`` request with ``206`` (``FileResponse`` does both),
    which browsers use to seek and to replay. ``Cache-Control: no-cache`` makes the browser ask again each time:
    turn ids restart when the database is new, so a cached ``reply-1.wav`` could be another session's line.

    ``variant`` is ``slow`` or ``simpler`` for a partner turn's help audio; the file name is built from the turn id,
    never taken from the client. ``v``, when given, is the stamp of the turn the page was drawn with: after a Redo the
    id can belong to another turn, whose audio must not play under the old one.

    Raises:
        Refusal: ``v`` is not this turn's stamp, the variant is unknown, the turn has no audio, its name is not a valid
            audio name, or the file is gone (404).
    """
    store = store_of(request)
    turn = store.get_turn(turn_id)
    if v is not None and v != turn.stamp:
        raise Refusal(404, _NOT_FOUND)
    if variant is None:
        name = turn.audio_path
    elif variant in _VARIANTS and turn.role == "partner":
        name = f"reply-{turn.id}-{variant}.wav"
    else:
        name = None
    if name is None:
        raise Refusal(404, _NOT_FOUND)
    dirs: audio.AudioDirs = request.app.state.audio_dirs
    try:
        path = audio.path_for(dirs, store.get_session(turn.session_id), name)
    except audio.AudioError as error:
        raise Refusal(404, _NOT_FOUND) from error
    if not path.is_file():
        raise Refusal(404, _NOT_FOUND)
    headers = {
        "X-Content-Type-Options": "nosniff",
        "Cross-Origin-Resource-Policy": "same-origin",
        "Cache-Control": "no-cache",
    }
    return FileResponse(path, media_type=_MEDIA_TYPES[path.suffix], headers=headers)


@router.post("/profile/playback-speed", name="playback_speed")
def playback_speed(
    request: Request, speed: Annotated[float, Form(ge=MIN_PLAYBACK_SPEED, le=MAX_PLAYBACK_SPEED)]
) -> Response:
    """Save how fast the browser plays the partner's audio (0.5 to 1.5); any other value answers 422."""
    store_of(request).update_profile(playback_speed=speed)
    return Response(status_code=204)


@router.post("/turns/{turn_id}/timing", name="turn_timing")
def turn_timing(request: Request, turn_id: int, reply_ms: Annotated[int, Form(ge=1, le=MAX_REPLY_MS)]) -> Response:
    """Store the browser-measured reply time of a partner turn (1 to 120000 ms); any other value answers 422.

    An unknown turn answers 404, and a turn that does not answer a spoken turn, or is already timed, answers 409.
    """
    store_of(request).set_reply_ms(turn_id, reply_ms)
    return Response(status_code=204)


# endregion

# region Helpers


def _stage(values: Sequence[int | None]) -> StageTiming | None:
    present = [v for v in values if v is not None]
    if not present:
        return None
    return StageTiming(len(present), statistics.median(present), max(present))


def _review_ms(session: Session) -> int | None:
    if session.review_started_at is None or session.review_ended_at is None:
        return None
    started = datetime.fromisoformat(session.review_started_at)
    ended = datetime.fromisoformat(session.review_ended_at)
    return round((ended - started).total_seconds() * 1000)


# endregion
