"""Tests for the replay route: ``GET /turns/{id}/audio``.

Covers: FR1.5, FR2, FR2.2, NFR1, NFR3, NFR5
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

import pytest
from fakes import FakeChatModel
from fastapi.testclient import TestClient

from fehlerheft import config, web
from fehlerheft.audio import AudioDirs
from fehlerheft.store import Session, Store, Turn
from fehlerheft.web.media import timing_summary

# region Test helpers

PORT = 8765
LOCAL = f"http://127.0.0.1:{PORT}"
ORIGIN = {"Origin": LOCAL}
WAV = b"RIFF\x00\x00\x00\x00WAVEfmt " + b"\x00" * 32
NAME = "rec-0123456789abcdef.wav"


@dataclass
class Rig:
    client: TestClient
    store: Store
    dirs: AudioDirs

    def voice_turn(self, session: Session, name: str = NAME, *, write: bool = True) -> Turn:
        turn = self.store.add_turn(
            session.id, role="learner", text="Hallo", input_mode="voice", audio_path=name, expected_last_role="none"
        )
        if write:
            folder = self.dirs.work / f"session-{session.id}"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / name).write_bytes(WAV)
        return turn


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    settings = config.Settings(
        port=PORT, config_dir=tmp_path / "config", data_dir=tmp_path / "data", cache_dir=tmp_path / "cache"
    )
    store = Store(tmp_path / "data" / "test.db")
    dirs = AudioDirs(tmp_path / "work", tmp_path / "kept")
    app = web.create_app(settings, store, FakeChatModel(), audio_dirs=dirs)
    return Rig(TestClient(app, base_url=LOCAL, raise_server_exceptions=False), store, dirs)


def _session(rig: Rig) -> Session:
    return rig.store.start_session(level="A2", scenario_key=None, live_model="m")


def _exchange(
    rig: Rig, session: Session, *, stt: int | None, llm: int | None, tts: int | None, reply: int | None = None
) -> Turn:
    """Store a spoken learner turn and the partner's reply to it; return the reply."""
    rig.store.add_turn(session.id, role="learner", text="Hallo", input_mode="voice", stt_ms=stt)
    partner = rig.store.add_turn(session.id, role="partner", text="Hallo!", llm_ms=llm, tts_ms=tts)
    if reply is not None:
        rig.store.set_reply_ms(partner.id, reply)
    return rig.store.get_turn(partner.id)


def _summary(rig: Rig, session: Session):
    return timing_summary(rig.store.list_turns(session.id), rig.store.get_session(session.id))


# endregion

# region GET /turns/{id}/audio


def test_turn_audio_serves_own_file_with_nosniff(rig: Rig) -> None:
    turn = rig.voice_turn(_session(rig))

    response = rig.client.get(f"/turns/{turn.id}/audio")

    assert response.status_code == 200
    assert response.content == WAV
    assert response.headers["content-type"] == "audio/wav"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cross-origin-resource-policy"] == "same-origin"


def test_turn_audio_range_request_partial_content(rig: Rig) -> None:
    turn = rig.voice_turn(_session(rig))

    response = rig.client.get(f"/turns/{turn.id}/audio", headers={"Range": "bytes=4-11"})

    assert response.status_code == 206
    assert response.content == WAV[4:12]
    assert response.headers["content-range"] == f"bytes 4-11/{len(WAV)}"
    assert response.headers["content-length"] == "8"
    assert response.headers["accept-ranges"] == "bytes"
    assert response.headers["content-type"] == "audio/wav"


def test_turn_audio_range_open_ended_whole_file(rig: Rig) -> None:
    turn = rig.voice_turn(_session(rig))

    response = rig.client.get(f"/turns/{turn.id}/audio", headers={"Range": "bytes=0-"})

    assert response.status_code == 206
    assert response.content == WAV
    assert response.headers["content-range"] == f"bytes 0-{len(WAV) - 1}/{len(WAV)}"


def test_turn_audio_range_past_end_not_satisfiable(rig: Rig) -> None:
    turn = rig.voice_turn(_session(rig))

    response = rig.client.get(f"/turns/{turn.id}/audio", headers={"Range": "bytes=900-"})

    assert response.status_code == 416


def test_turn_audio_asks_browser_to_revalidate(rig: Rig) -> None:
    turn = rig.voice_turn(_session(rig))

    response = rig.client.get(f"/turns/{turn.id}/audio")

    assert response.headers["cache-control"] == "no-cache"


def test_turn_audio_head_returns_length_without_body(rig: Rig) -> None:
    turn = rig.voice_turn(_session(rig))

    response = rig.client.head(f"/turns/{turn.id}/audio")

    assert response.status_code == 200
    assert response.content == b""
    assert response.headers["content-length"] == str(len(WAV))
    assert response.headers["content-type"] == "audio/wav"


def test_turn_audio_replayable_after_end(rig: Rig) -> None:
    session = _session(rig)
    turn = rig.voice_turn(session)
    rig.store.end_session(session.id)

    assert rig.client.get(f"/turns/{turn.id}/audio").status_code == 200


def test_turn_audio_after_review_start_not_found(rig: Rig) -> None:
    session = _session(rig)
    turn = rig.voice_turn(session)
    rig.store.end_session(session.id)

    rig.client.post(f"/sessions/{session.id}/review", headers=ORIGIN)  # keep-audio off: the folder is deleted

    assert rig.client.get(f"/turns/{turn.id}/audio").status_code == 404


def test_turn_audio_slow_and_simpler_variants_served(rig: Rig) -> None:
    session = _session(rig)
    partner = rig.store.add_turn(session.id, role="partner", text="Hallo", expected_last_role="none")
    folder = rig.dirs.work / f"session-{session.id}"
    folder.mkdir(parents=True)
    (folder / f"reply-{partner.id}-slow.wav").write_bytes(WAV)

    assert rig.client.get(f"/turns/{partner.id}/audio?variant=slow").content == WAV
    assert rig.client.get(f"/turns/{partner.id}/audio?variant=simpler").status_code == 404  # not made yet


@pytest.mark.parametrize("variant", [None, "slow", "simpler"])
def test_turn_audio_other_stamp_not_found(rig: Rig, variant: str | None) -> None:
    session = _session(rig)
    partner = rig.store.add_turn(session.id, role="partner", text="Hallo", expected_last_role="none")
    folder = rig.dirs.work / f"session-{session.id}"
    folder.mkdir(parents=True)
    name = f"reply-{partner.id}{'' if variant is None else '-' + variant}.wav"
    (folder / name).write_bytes(WAV)
    rig.store.set_turn_audio(partner.id, f"reply-{partner.id}.wav", 1)
    query = {} if variant is None else {"variant": variant}

    def fetch(**extra: str) -> int:
        return rig.client.get(f"/turns/{partner.id}/audio", params={**query, **extra}).status_code

    assert fetch(v=partner.stamp) == 200
    assert fetch() == 200
    assert fetch(v="1") == 404
    assert fetch(v="") == 404


@pytest.mark.parametrize("variant", ["fast", "../x", "", "SLOW"])
def test_turn_audio_unknown_variant_not_found(rig: Rig, variant: str) -> None:
    session = _session(rig)
    partner = rig.store.add_turn(session.id, role="partner", text="Hallo", expected_last_role="none")
    folder = rig.dirs.work / f"session-{session.id}"
    folder.mkdir(parents=True)
    (folder / f"reply-{partner.id}-slow.wav").write_bytes(WAV)

    assert rig.client.get(f"/turns/{partner.id}/audio", params={"variant": variant}).status_code == 404


def test_turn_audio_variant_of_learner_turn_not_found(rig: Rig) -> None:
    turn = rig.voice_turn(_session(rig))

    assert rig.client.get(f"/turns/{turn.id}/audio?variant=slow").status_code == 404


def test_turn_audio_other_session_file_not_found(rig: Rig) -> None:
    first = _session(rig)
    rig.voice_turn(first)
    rig.store.end_session(first.id)
    second = _session(rig)
    turn = rig.voice_turn(second, write=False)  # the name exists only in the first session's folder

    assert rig.client.get(f"/turns/{turn.id}/audio").status_code == 404


def test_turn_audio_no_audio_or_unknown_turn_not_found(rig: Rig) -> None:
    turn = rig.store.add_turn(_session(rig).id, role="learner", text="Hallo", input_mode="typed")

    assert rig.client.get(f"/turns/{turn.id}/audio").status_code == 404
    assert rig.client.get("/turns/999/audio").status_code == 404


@pytest.mark.parametrize("name", ["../x.wav", "rec-x.exe", "/etc/passwd"])
def test_turn_audio_unsafe_stored_name_not_found(rig: Rig, name: str) -> None:
    session = _session(rig)
    turn = rig.voice_turn(session, name, write=False)
    (rig.dirs.work / f"session-{session.id}").mkdir(parents=True)
    (rig.dirs.work / "x.wav").write_bytes(WAV)

    assert rig.client.get(f"/turns/{turn.id}/audio").status_code == 404


def test_turn_audio_file_deleted_not_found(rig: Rig) -> None:
    turn = rig.voice_turn(_session(rig), write=False)

    assert rig.client.get(f"/turns/{turn.id}/audio").status_code == 404


# endregion


# region GET /turns/{id}/audio for partner turns


def test_turn_audio_serves_partner_wav(rig: Rig) -> None:
    session = _session(rig)
    turn = rig.store.add_turn(session.id, role="partner", text="Hallo", audio_path="reply-1.wav")
    folder = rig.dirs.work / f"session-{session.id}"
    folder.mkdir(parents=True)
    (folder / "reply-1.wav").write_bytes(WAV)

    response = rig.client.get(f"/turns/{turn.id}/audio")

    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/wav"
    assert response.content == WAV


# endregion

# region POST /profile/playback-speed


def test_playback_speed_saved_to_profile(rig: Rig) -> None:
    response = rig.client.post("/profile/playback-speed", data={"speed": "0.8"}, headers=ORIGIN)

    assert response.status_code == 204
    assert rig.store.get_profile().playback_speed == 0.8


@pytest.mark.parametrize("value", ["0.4", "1.6", "fast"])
def test_playback_speed_out_of_range_rejected(rig: Rig, value: str) -> None:
    response = rig.client.post("/profile/playback-speed", data={"speed": value}, headers=ORIGIN)

    assert response.status_code == 422
    assert rig.store.get_profile().playback_speed == 0.8


def test_session_page_renders_playback_speed(rig: Rig) -> None:
    session = _session(rig)
    rig.store.update_profile(playback_speed=0.7)

    page = rig.client.get(f"/sessions/{session.id}")

    assert 'id="playback-speed"' in page.text
    assert 'min="0.5" max="1.5"' in page.text
    assert 'value="0.7"' in page.text
    assert "/profile/playback-speed" in page.text


# endregion

# region timing_summary


def test_timing_summary_medians_and_max_per_stage(rig: Rig) -> None:
    session = _session(rig)
    _exchange(rig, session, stt=400, llm=1000, tts=500, reply=2500)
    _exchange(rig, session, stt=600, llm=3000, tts=700, reply=4500)

    summary = _summary(rig, session)

    assert summary.voice_turns == 2
    assert (summary.stt.median_ms, summary.stt.max_ms) == (500, 600)
    assert (summary.llm.median_ms, summary.llm.max_ms) == (2000, 3000)
    assert (summary.tts.median_ms, summary.tts.max_ms) == (600, 700)
    assert (summary.end_to_end.median_ms, summary.end_to_end.max_ms) == (3500, 4500)
    assert (summary.unexplained.median_ms, summary.unexplained.max_ms) == (400, 600)  # 600 and 200


def test_timing_summary_no_voice_turns_says_so(rig: Rig) -> None:
    session = _session(rig)
    rig.store.add_turn(session.id, role="partner", text="Hallo", llm_ms=900)
    rig.store.add_turn(session.id, role="learner", text="Hallo", input_mode="typed")

    summary = _summary(rig, session)

    assert summary.voice_turns == 0
    assert summary.stt is summary.end_to_end is summary.unexplained is None
    assert summary.end_to_end_over_target is False
    assert "Timing" not in rig.client.get(f"/sessions/{session.id}").text


def test_timing_summary_flags_median_over_3_s(rig: Rig) -> None:
    session = _session(rig)
    _exchange(rig, session, stt=1, llm=1, tts=1, reply=3001)
    assert _summary(rig, session).end_to_end_over_target is True

    other = _session(rig)
    _exchange(rig, other, stt=1, llm=1, tts=1, reply=3000)
    assert _summary(rig, other).end_to_end_over_target is False


def test_timing_summary_includes_review_duration(rig: Rig) -> None:
    session = _session(rig)
    turns = rig.store.list_turns(session.id)
    running = replace(session, review_started_at="2026-01-01T10:00:00+00:00", review_ended_at=None)
    assert timing_summary(turns, running).review_ms is None  # still running

    done = replace(running, review_ended_at="2026-01-01T10:01:30.250000+00:00")
    summary = timing_summary(turns, done)

    assert summary.review_ms == 90250
    assert summary.review_over_target is False


def test_timing_summary_review_over_two_minutes_flags_target(rig: Rig) -> None:
    session = replace(
        _session(rig), review_started_at="2026-01-01T10:00:00+00:00", review_ended_at="2026-01-01T10:02:00.001000+00:00"
    )
    summary = timing_summary([], session)
    assert summary.review_ms == 120001
    assert summary.review_over_target is True


# endregion

# region POST /turns/{id}/timing


def test_turn_timing_stored_once(rig: Rig) -> None:
    reply = _exchange(rig, _session(rig), stt=1, llm=1, tts=1)

    first = rig.client.post(f"/turns/{reply.id}/timing", data={"reply_ms": "1800"}, headers=ORIGIN)
    second = rig.client.post(f"/turns/{reply.id}/timing", data={"reply_ms": "900"}, headers=ORIGIN)

    assert (first.status_code, second.status_code) == (204, 409)
    assert rig.store.get_turn(reply.id).reply_ms == 1800


@pytest.mark.parametrize("value", ["0", "-5", "120001", "soon", ""])
def test_turn_timing_out_of_range_rejected(rig: Rig, value: str) -> None:
    reply = _exchange(rig, _session(rig), stt=1, llm=1, tts=1)

    response = rig.client.post(f"/turns/{reply.id}/timing", data={"reply_ms": value}, headers=ORIGIN)

    assert response.status_code == 422
    assert rig.store.get_turn(reply.id).reply_ms is None


def test_turn_timing_learner_turn_refused(rig: Rig) -> None:
    turn = rig.voice_turn(_session(rig))

    response = rig.client.post(f"/turns/{turn.id}/timing", data={"reply_ms": "1000"}, headers=ORIGIN)

    assert response.status_code == 409
    assert rig.store.get_turn(turn.id).reply_ms is None


def test_turn_timing_unknown_turn_not_found(rig: Rig) -> None:
    assert rig.client.post("/turns/404/timing", data={"reply_ms": "1000"}, headers=ORIGIN).status_code == 404


def test_turn_timing_foreign_origin_refused(rig: Rig) -> None:
    reply = _exchange(rig, _session(rig), stt=1, llm=1, tts=1)

    response = rig.client.post(
        f"/turns/{reply.id}/timing", data={"reply_ms": "1000"}, headers={"Origin": "http://evil.example"}
    )

    assert response.status_code == 403
    assert rig.store.get_turn(reply.id).reply_ms is None


def test_session_page_renders_timing_section(rig: Rig) -> None:
    session = _session(rig)
    _exchange(rig, session, stt=400, llm=1000, tts=500, reply=3500)

    page = rig.client.get(f"/sessions/{session.id}").text

    assert '<details class="timing">' in page
    assert "1 spoken turn." in page
    assert "End to end median is 3.5 s against the 3 s target" in page
    assert "over the target" in page


# endregion
