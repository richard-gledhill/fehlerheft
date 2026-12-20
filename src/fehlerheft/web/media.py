"""Media routes: replay a turn's audio and save the playback speed (FR1.5, FR2.2, NFR1).

Only a file the ``audio`` module resolves for the turn's own session is served: the name comes from the database, and
``audio.path_for`` checks its shape and that it stays inside the session's folder.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Form, Request, Response
from fastapi.responses import FileResponse

from fehlerheft import audio
from fehlerheft.web.common import store_of
from fehlerheft.web.sessions import Refusal

__all__ = ["router"]

# region Constants and types

_MEDIA_TYPES = {".webm": "audio/webm", ".ogg": "audio/ogg", ".mp4": "audio/mp4", ".wav": "audio/wav"}
_VARIANTS = ("slow", "simpler")
_NOT_FOUND = "There is no recording for this turn."

router = APIRouter()

MIN_PLAYBACK_SPEED = 0.5
MAX_PLAYBACK_SPEED = 1.5

# endregion

# region Public API


@router.get("/turns/{turn_id}/audio", name="turn_audio")
def turn_audio(request: Request, turn_id: int, variant: str | None = None) -> Response:
    """Serve the turn's own audio file with an explicit media type, ``nosniff`` and a same-origin resource policy.

    ``variant`` is ``slow`` or ``simpler`` for a partner turn's help audio; the file name is built from the turn id,
    never taken from the client.

    Raises:
        Refusal: The variant is unknown, the turn has no audio, its name is not a valid audio name, or the file is
            gone (404).
    """
    store = store_of(request)
    turn = store.get_turn(turn_id)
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
    headers = {"X-Content-Type-Options": "nosniff", "Cross-Origin-Resource-Policy": "same-origin"}
    return FileResponse(path, media_type=_MEDIA_TYPES[path.suffix], headers=headers)


@router.post("/profile/playback-speed", name="playback_speed")
def playback_speed(
    request: Request, speed: Annotated[float, Form(ge=MIN_PLAYBACK_SPEED, le=MAX_PLAYBACK_SPEED)]
) -> Response:
    """Save how fast the browser plays the partner's audio (0.5 to 1.5); any other value answers 422."""
    store_of(request).update_profile(playback_speed=speed)
    return Response(status_code=204)


# endregion
