"""Tests for the audio module.

Covers: FR2.2, NFR1, NFR8
"""

from __future__ import annotations

import io
import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from fehlerheft import audio
from fehlerheft.audio import AudioDirs, AudioError
from fehlerheft.store import Session, SessionStatus, Store

# region Test helpers

WEBM = b"\x1a\x45\xdf\xa3" + b"\x00" * 20
REC = "rec-0123456789abcdef.webm"


def _dirs(tmp_path: Path) -> AudioDirs:
    return AudioDirs(work=tmp_path / "cache" / "audio", kept=tmp_path / "data" / "audio")


def _store(tmp_path: Path) -> Store:
    return Store(tmp_path / "data" / "fehlerheft.db")


def _session(store: Store, status: str = "active") -> Session:
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    if status == "ended":
        store.end_session(session.id)
    elif status in ("reviewing", "reviewed"):
        store.end_session(session.id)
        store.set_session_status(session.id, "reviewing", expected="ended")
        if status == "reviewed":
            store.set_session_status(session.id, "reviewed", expected="reviewing")
    return store.get_session(session.id)


def _put(folder: Path, *names: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        (folder / name).write_bytes(b"x")


# endregion

# region Public API

# region sniff


@pytest.mark.parametrize(
    ("head", "extension"),
    [
        (WEBM, "webm"),
        (b"OggS\x00\x02" + b"\x00" * 10, "ogg"),
        (b"\x00\x00\x00\x18ftypmp42", "mp4"),
        (b"RIFF\x24\x00\x00\x00WAVEfmt ", "wav"),
    ],
)
def test_sniff_known_containers_return_extension(head: bytes, extension: str) -> None:
    assert audio.sniff(head) == extension


@pytest.mark.parametrize("head", [b"", b"MZ\x90\x00" + b"\x00" * 10, b"RIFF\x00\x00\x00\x00AVI LIST"])
def test_sniff_unknown_bytes_raise(head: bytes) -> None:
    with pytest.raises(AudioError):
        audio.sniff(head)


# endregion

# region save_upload


def test_save_upload_writes_server_named_file(tmp_path: Path) -> None:
    dirs = _dirs(tmp_path)
    name = audio.save_upload(io.BytesIO(WEBM), dirs, 4)
    assert audio.path_for(dirs, _fake_session(4, "active"), name) == (dirs.work / "session-4" / name).resolve()
    assert (dirs.work / "session-4" / name).read_bytes() == WEBM
    assert [p.name for p in (dirs.work / "session-4").iterdir()] == [name]


def test_save_upload_over_limit_raises_leaves_no_file(tmp_path: Path) -> None:
    dirs = _dirs(tmp_path)
    big = io.BytesIO(WEBM + b"\x00" * audio.MAX_UPLOAD_BYTES)
    with pytest.raises(AudioError):
        audio.save_upload(big, dirs, 1)
    assert list((dirs.work / "session-1").iterdir()) == []


def test_save_upload_unknown_type_raises_creates_nothing(tmp_path: Path) -> None:
    dirs = _dirs(tmp_path)
    with pytest.raises(AudioError):
        audio.save_upload(io.BytesIO(b"not audio at all"), dirs, 1)
    assert not dirs.work.exists()


# endregion

# region path_for


def _fake_session(session_id: int, status: SessionStatus) -> Session:
    return Session(session_id, "t", None, "A2", None, "m", None, status, None, None, None)


@pytest.mark.parametrize(
    "name",
    [
        "../x.wav",
        "C:/Windows/x.wav",
        "/etc/passwd",
        "rec-x.exe",
        "rec-0123456789abcdef.wav\n",
        f"../session-2/{REC}",
        "reply-1-fast.wav",
    ],
)
def test_path_for_unsafe_name_raises(tmp_path: Path, name: str) -> None:
    with pytest.raises(AudioError):
        audio.path_for(_dirs(tmp_path), _fake_session(1, "active"), name)


@pytest.mark.parametrize(("status", "root"), [("active", "work"), ("ended", "work"), ("reviewing", "kept")])
def test_path_for_picks_folder_by_status(tmp_path: Path, status: SessionStatus, root: str) -> None:
    dirs = _dirs(tmp_path)
    path = audio.path_for(dirs, _fake_session(3, status), "reply-9-slow.wav")
    assert path == (getattr(dirs, root) / "session-3" / "reply-9-slow.wav").resolve()


# endregion

# region delete_turn_audio and is_newer_than


def test_delete_turn_audio_locked_file_does_not_stop_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    dirs, store = _dirs(tmp_path), _store(tmp_path)
    session = _session(store)
    learner = store.add_turn(session.id, role="learner", text="x", audio_path=REC)
    partner = store.add_turn(session.id, role="partner", text="y")
    other = "rec-ffffffffffffffff.webm"
    reply = [f"reply-{partner.id}{suffix}.wav" for suffix in ("", "-slow", "-simpler")]
    _put(dirs.work / f"session-{session.id}", REC, other, *reply)
    real = Path.unlink

    def unlink(path: Path, missing_ok: bool = False) -> None:
        if path.name == REC:
            msg = "in use"
            raise PermissionError(msg)
        real(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)

    audio.delete_turn_audio(dirs, session.id, [learner, partner])

    assert sorted(p.name for p in (dirs.work / f"session-{session.id}").iterdir()) == [REC, other]
    assert f"Could not delete {REC}" in caplog.text


def test_save_reply_stamps_file_with_turn_clock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dirs, fixed = _dirs(tmp_path), 1_000_000_000_123_456_700  # a whole number of NTFS's 100 ns steps
    monkeypatch.setattr(audio.time, "time_ns", lambda: fixed)

    name = audio.save_reply(dirs, 1, 2, b"x")

    assert (dirs.work / "session-1" / name).stat().st_mtime_ns == fixed


def test_is_newer_than_compares_saved_reply_with_time(tmp_path: Path) -> None:
    dirs = _dirs(tmp_path)
    before = datetime.fromtimestamp(time.time_ns() // 1000 / 1_000_000, UTC) - timedelta(milliseconds=1)
    path = dirs.work / "session-1" / audio.save_reply(dirs, 1, 2, b"x", "slow")

    assert audio.is_newer_than(path, before.isoformat())
    assert not audio.is_newer_than(path, (datetime.now(UTC) + timedelta(seconds=1)).isoformat())
    assert not audio.is_newer_than(path.with_name("reply-3-slow.wav"), before.isoformat())


# endregion

# region finish_session


def test_finish_session_keep_off_deletes_folder(tmp_path: Path) -> None:
    dirs = _dirs(tmp_path)
    _put(dirs.work / "session-1", REC, "reply-1.wav")
    _put(dirs.work / "session-2", REC)
    audio.finish_session(dirs, 1, keep=False)
    assert not (dirs.work / "session-1").exists()
    assert (dirs.work / "session-2").exists()
    assert not dirs.kept.exists()
    audio.finish_session(dirs, 1, keep=False)  # nothing left: no error


def test_finish_session_keep_on_moves_recordings_only(tmp_path: Path) -> None:
    dirs = _dirs(tmp_path)
    _put(dirs.work / "session-1", REC, "reply-1.wav", "reply-1-slow.wav")
    audio.finish_session(dirs, 1, keep=True)
    assert not (dirs.work / "session-1").exists()
    assert [p.name for p in (dirs.kept / "session-1").iterdir()] == [REC]
    assert (dirs.kept / "session-1" / REC).read_bytes() == b"x"


@pytest.mark.parametrize("through", ["finish_session", "clean_orphans"])
def test_finish_session_keep_drops_recordings_no_turn_holds(tmp_path: Path, through: str) -> None:
    # A recording of a turn removed with Redo, left over because it was locked then.
    dirs, store = _dirs(tmp_path), _store(tmp_path)
    session = _session(store)
    store.add_turn(session.id, role="learner", text="x", audio_path=REC)
    store.end_session(session.id)
    store.set_session_status(session.id, "reviewing", expected="ended")
    _put(dirs.work / f"session-{session.id}", REC, "rec-ffffffffffffffff.webm")

    if through == "finish_session":
        audio.finish_session(dirs, session.id, True, [REC, None])
    else:
        audio.clean_orphans(dirs, store, keep=True)

    assert [p.name for p in (dirs.kept / f"session-{session.id}").iterdir()] == [REC]
    assert not (dirs.work / f"session-{session.id}").exists()


# endregion

# region delete_session_audio


def test_delete_session_audio_removes_both_folders_only(tmp_path: Path) -> None:
    dirs = _dirs(tmp_path)
    for root in (dirs.work, dirs.kept):
        _put(root / "session-1", REC)
        _put(root / "session-2", REC)

    audio.delete_session_audio(dirs, 1)

    for root in (dirs.work, dirs.kept):
        assert [p.name for p in root.iterdir()] == ["session-2"]


def test_delete_session_audio_missing_folders_are_fine(tmp_path: Path) -> None:
    dirs = _dirs(tmp_path)

    audio.delete_session_audio(dirs, 1)

    assert not dirs.work.exists()
    assert not dirs.kept.exists()


@pytest.mark.parametrize("locked", ["work", "kept"])
def test_delete_session_audio_locked_file_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, locked: str) -> None:
    dirs = _dirs(tmp_path)
    folder = getattr(dirs, locked) / "session-1"
    _put(folder, REC)
    real = os.unlink

    def unlink(path: str, *args: Any, **kwargs: Any) -> None:
        if os.path.basename(path) == REC:
            msg = "in use"
            raise PermissionError(msg)
        real(path, *args, **kwargs)

    monkeypatch.setattr(os, "unlink", unlink)

    with pytest.raises(PermissionError):
        audio.delete_session_audio(dirs, 1)

    assert (folder / REC).exists()


# endregion

# region clean_orphans


def test_clean_orphans_spares_active_and_ended(tmp_path: Path) -> None:
    dirs, store = _dirs(tmp_path), _store(tmp_path)
    live = [_session(store, s) for s in ("active", "ended")]
    for session in live:
        _put(dirs.work / f"session-{session.id}", REC)
    assert audio.clean_orphans(dirs, store, keep=False) == []
    assert all((dirs.work / f"session-{s.id}").exists() for s in live)


def test_clean_orphans_finishes_reviewing_reviewed_and_unknown(tmp_path: Path) -> None:
    dirs, store = _dirs(tmp_path), _store(tmp_path)
    reviewing = store.start_session(level="A2", scenario_key=None, live_model="m")
    store.add_turn(reviewing.id, role="partner", text="Hallo", audio_path="reply-1.wav")
    learner = store.add_turn(reviewing.id, role="learner", text="Hi", input_mode="voice", audio_path=REC)
    store.end_session(reviewing.id)
    store.set_session_status(reviewing.id, "reviewing", expected="ended")
    _put(dirs.work / f"session-{reviewing.id}", REC, "reply-1.wav")
    reviewed = _session(store, "reviewed")
    _put(dirs.work / f"session-{reviewed.id}", REC)
    _put(dirs.work / "session-999", REC)
    _put(dirs.work, "stray.txt")
    (dirs.work / "other-folder").mkdir()
    assert audio.clean_orphans(dirs, store, keep=True) == [reviewing.id, reviewed.id, 999]
    assert [p.name for p in (dirs.kept / f"session-{reviewing.id}").iterdir()] == [REC]
    assert not (dirs.work / "session-999").exists()
    assert (dirs.work / "other-folder").exists()
    turns = store.list_turns(reviewing.id)
    assert [t.audio_path for t in turns] == [None, learner.audio_path]


def test_clean_orphans_keep_off_spares_paths_of_kept_recordings(tmp_path: Path) -> None:
    dirs, store = _dirs(tmp_path), _store(tmp_path)
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    store.add_turn(session.id, role="learner", text="Hi", input_mode="voice", audio_path=REC)
    store.end_session(session.id)
    store.set_session_status(session.id, "reviewing", expected="ended")
    _put(dirs.work / f"session-{session.id}", "reply-1.wav")
    _put(dirs.kept / f"session-{session.id}", REC)
    assert audio.clean_orphans(dirs, store, keep=False) == [session.id]
    assert [t.audio_path for t in store.list_turns(session.id)] == [REC]
    assert (dirs.kept / f"session-{session.id}" / REC).is_file()


def test_clean_orphans_os_error_logged_and_other_folders_cleaned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    dirs, store = _dirs(tmp_path), _store(tmp_path)
    _put(dirs.work / "session-998", REC)
    _put(dirs.work / "session-999", REC)
    real = audio.finish_session

    def locked(dirs_: AudioDirs, session_id: int, keep: bool) -> None:
        if session_id == 998:
            msg = "locked"
            raise PermissionError(msg)
        real(dirs_, session_id, keep)

    monkeypatch.setattr(audio, "finish_session", locked)
    assert audio.clean_orphans(dirs, store, keep=False) == [999]
    assert (dirs.work / "session-998").exists()
    assert "Could not clean up the audio of session 998" in caplog.text


def test_clean_orphans_missing_work_folder_returns_empty(tmp_path: Path) -> None:
    assert audio.clean_orphans(_dirs(tmp_path), _store(tmp_path), keep=False) == []


# endregion

# endregion
