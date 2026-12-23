"""Session-scoped audio files: uploads, safe paths and cleanup (FR2.2, NFR1, NFR8).

Recordings and partner audio live in a working folder under the user cache folder until the review starts. Then the
folder is deleted, unless the learner keeps their recordings: those move to the user data folder. File names always
come from the server, never from the client, and ``turn.audio_path`` holds the bare name.
"""

from __future__ import annotations

import contextlib
import logging
import re
import secrets
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO

from fehlerheft.store import NotFoundError

if TYPE_CHECKING:
    from fehlerheft.store import Session, Store

__all__ = [
    "MAX_UPLOAD_BYTES",
    "AudioDirs",
    "AudioError",
    "clean_orphans",
    "discard_reply",
    "finish_session",
    "has_recordings",
    "path_for",
    "save_reply",
    "save_upload",
    "sniff",
]

# region Constants and types

_logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 8 * 1024 * 1024
_CHUNK = 64 * 1024
_NAME_PATTERN = re.compile(r"(rec-[0-9a-f]{16}|reply-\d+(-slow|-simpler)?)\.(webm|ogg|mp4|wav)")
_FOLDER_PATTERN = re.compile(r"session-(\d+)")
_SNIFF_BYTES = 12
_PLAYABLE = ("active", "ended")


@dataclass(frozen=True)
class AudioDirs:
    """The two audio roots: the working folder (cache) and the kept folder (data)."""

    work: Path
    kept: Path


# endregion

# region Errors


class AudioError(Exception):
    """An upload is too large or not a known audio type, or an audio file name or path is unsafe."""


# endregion

# region Public API


def sniff(head: bytes) -> str:
    """Name the container of an upload from its first bytes; the client's content type is ignored.

    Args:
        head: At least the first 12 bytes of the file.

    Returns:
        The extension: ``webm``, ``ogg``, ``mp4`` or ``wav``.

    Raises:
        AudioError: The bytes match no known container.
    """
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "webm"
    if head.startswith(b"OggS"):
        return "ogg"
    if head[4:8] == b"ftyp":
        return "mp4"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "wav"
    msg = "Unknown audio type."
    raise AudioError(msg)


def save_upload(stream: BinaryIO, dirs: AudioDirs, session_id: int) -> str:
    """Save an uploaded recording as ``rec-<16 hex>.<ext>`` in the session's working folder.

    Reads in chunks and stops at :data:`MAX_UPLOAD_BYTES`; the file appears atomically, so a failure leaves nothing.

    Args:
        stream: The uploaded file, opened for reading bytes.
        dirs: The audio roots.
        session_id: The session the recording belongs to.

    Returns:
        The bare file name, to store in ``turn.audio_path``.

    Raises:
        AudioError: The upload is over the limit or of an unknown type.
    """
    folder = _session_folder(dirs.work, session_id)
    first = stream.read(_CHUNK)
    extension = sniff(first[:_SNIFF_BYTES])
    folder.mkdir(parents=True, exist_ok=True)
    name = f"rec-{secrets.token_hex(8)}.{extension}"
    temporary = folder / f".upload-{secrets.token_hex(8)}.tmp"
    try:
        total = 0
        with temporary.open("wb") as out:
            chunk = first
            while chunk:
                total += len(chunk)
                if total > MAX_UPLOAD_BYTES:
                    msg = "The recording is too large."
                    raise AudioError(msg)
                out.write(chunk)
                chunk = stream.read(_CHUNK)
        temporary.replace(folder / name)
    finally:
        with contextlib.suppress(OSError):
            temporary.unlink(missing_ok=True)
    return name


def save_reply(dirs: AudioDirs, session_id: int, turn_id: int, wav: bytes, variant: str | None = None) -> str:
    """Save a partner turn's synthesized speech as ``reply-<turn id>[-<variant>].wav`` in the session's working folder.

    Args:
        dirs: The audio roots.
        session_id: The session the partner turn belongs to.
        turn_id: The partner turn, which names the file.
        wav: The WAV bytes.
        variant: ``None`` for the reply itself, or ``"slow"`` or ``"simpler"`` for the help variants.

    Returns:
        The bare file name, to store in ``turn.audio_path``.

    Raises:
        AudioError: The variant is unknown.
        OSError: The file cannot be written.
    """
    if variant not in (None, "slow", "simpler"):
        msg = "Unknown audio variant."
        raise AudioError(msg)
    folder = _session_folder(dirs.work, session_id)
    folder.mkdir(parents=True, exist_ok=True)
    name = f"reply-{turn_id}{'' if variant is None else '-' + variant}.wav"
    temporary = folder / f".reply-{secrets.token_hex(8)}.tmp"
    try:
        temporary.write_bytes(wav)
        temporary.replace(folder / name)
    finally:
        with contextlib.suppress(OSError):
            temporary.unlink(missing_ok=True)
    return name


def discard_reply(dirs: AudioDirs, session_id: int, name: str) -> None:
    """Delete a reply file from the session's working folder, if it is there.

    Args:
        dirs: The audio roots.
        session_id: The session that owns the file.
        name: The bare file name ``save_reply`` returned.
    """
    (_session_folder(dirs.work, session_id) / name).unlink(missing_ok=True)


def path_for(dirs: AudioDirs, session: Session, name: str) -> Path:
    """Resolve a stored audio file name to its path: the working folder while the session is active or ended.

    Args:
        dirs: The audio roots.
        session: The session that owns the file.
        name: A bare file name as stored in ``turn.audio_path``.

    Returns:
        The path; the file may not exist.

    Raises:
        AudioError: The name is not one the server makes, or the path leaves the session's folder.
    """
    if not _NAME_PATTERN.fullmatch(name):
        msg = "Not an audio file name."
        raise AudioError(msg)
    root = dirs.work if session.status in _PLAYABLE else dirs.kept
    folder = _session_folder(root, session.id).resolve()
    path = (folder / name).resolve()
    if not path.is_relative_to(folder):
        msg = "Audio path is outside the session folder."
        raise AudioError(msg)
    return path


def finish_session(dirs: AudioDirs, session_id: int, keep: bool) -> None:
    """Delete the session's working folder; with ``keep``, first move the learner recordings to the kept folder.

    Partner audio is never kept, because it can be made again. Safe to call twice.

    Args:
        dirs: The audio roots.
        session_id: The session whose review starts.
        keep: Whether the learner keeps their recordings.
    """
    work = _session_folder(dirs.work, session_id)
    if not work.is_dir():
        return
    if keep:
        target = _session_folder(dirs.kept, session_id)
        for file in sorted(work.glob("rec-*")):
            target.mkdir(parents=True, exist_ok=True)
            shutil.move(file, target / file.name)
    shutil.rmtree(work, ignore_errors=True)


def has_recordings(dirs: AudioDirs, session_id: int) -> bool:
    """Whether learner recordings are still in the session's working folder, as after a failed deletion."""
    return any(_session_folder(dirs.work, session_id).glob("rec-*"))


def clean_orphans(dirs: AudioDirs, store: Store, keep: bool) -> list[int]:
    """Finish every working folder whose session is neither active nor ended (or unknown) and clear its paths.

    A folder that cannot be finished (for example a locked file on Windows) is logged and left for the next start.
    Learner paths stay when their recordings are in the kept folder, even if ``keep`` is off now.

    Args:
        dirs: The audio roots.
        store: The database, to look up each session's status.
        keep: Whether the learner keeps their recordings.

    Returns:
        The session ids that were cleaned up.
    """
    cleaned: list[int] = []
    if not dirs.work.is_dir():
        return cleaned
    for folder in sorted(dirs.work.iterdir()):
        match = _FOLDER_PATTERN.fullmatch(folder.name)
        if match is None or not folder.is_dir():
            continue
        session_id = int(match.group(1))
        try:
            in_use = store.get_session(session_id).status in _PLAYABLE
            known = True
        except NotFoundError:
            in_use = False
            known = False
        if in_use:
            continue
        try:
            finish_session(dirs, session_id, keep)
        except OSError:  # a locked file must not stop the app from starting
            _logger.exception("Could not clean up the audio of session %d", session_id)
            continue
        if known:
            # Recordings already in the kept folder stay on disk, so their paths must stay too (NFR8).
            kept_exists = _session_folder(dirs.kept, session_id).is_dir()
            store.clear_audio_paths(session_id, keep_learner=keep or kept_exists)
        _logger.info("Cleaned up audio of session %d", session_id)
        cleaned.append(session_id)
    return cleaned


# endregion

# region Helpers


def _session_folder(root: Path, session_id: int) -> Path:
    return root / f"session-{session_id}"


# endregion
