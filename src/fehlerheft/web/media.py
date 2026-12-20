"""Media routes: replay a turn's audio (FR2.2, NFR1).

Only a file the ``audio`` module resolves for the turn's own session is served: the name comes from the database, and
``audio.path_for`` checks its shape and that it stays inside the session's folder.
"""

from __future__ import annotations

from fastapi import APIRouter, Request, Response
from fastapi.responses import FileResponse

from fehlerheft import audio
from fehlerheft.web.common import store_of
from fehlerheft.web.sessions import Refusal

__all__ = ["router"]

# region Constants and types

_MEDIA_TYPES = {".webm": "audio/webm", ".ogg": "audio/ogg", ".mp4": "audio/mp4", ".wav": "audio/wav"}
_NOT_FOUND = "There is no recording for this turn."

router = APIRouter()

# endregion

# region Public API


@router.get("/turns/{turn_id}/audio", name="turn_audio")
def turn_audio(request: Request, turn_id: int) -> Response:
    """Serve the turn's own audio file with an explicit media type, ``nosniff`` and a same-origin resource policy.

    Raises:
        Refusal: The turn has no audio, its name is not a valid audio name, or the file is gone (404).
    """
    store = store_of(request)
    turn = store.get_turn(turn_id)
    if turn.audio_path is None:
        raise Refusal(404, _NOT_FOUND)
    dirs: audio.AudioDirs = request.app.state.audio_dirs
    try:
        path = audio.path_for(dirs, store.get_session(turn.session_id), turn.audio_path)
    except audio.AudioError as error:
        raise Refusal(404, _NOT_FOUND) from error
    if not path.is_file():
        raise Refusal(404, _NOT_FOUND)
    headers = {"X-Content-Type-Options": "nosniff", "Cross-Origin-Resource-Policy": "same-origin"}
    return FileResponse(path, media_type=_MEDIA_TYPES[path.suffix], headers=headers)


# endregion
