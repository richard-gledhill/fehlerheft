"""Tests for ``fehlerheft eval-stt``.

Covers: PRD riskiest assumption (mistakes survive transcription), FR2, NFR3 (STT time)
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fakes import FakeTranscriber

from fehlerheft import cli, eval_stt
from fehlerheft.eval_stt import MalformedBracketsError, align, evaluate, normalise, parse_reference
from fehlerheft.models import FasterWhisperTranscriber, ModelError

# region Test helpers


def _pair(folder: Path, stem: str, text: str, audio: str = "wav") -> None:
    (folder / f"{stem}.{audio}").write_bytes(b"")
    (folder / f"{stem}.txt").write_text(text, encoding="utf-8")


def _file(name: str, stt_ms: float) -> eval_stt.FileResult:
    return eval_stt.FileResult(name, "text", 1, 1, 0, 3, 0.0, stt_ms)


# endregion

# region Constants and types

# region Report


def test_report_timing_leaves_out_cold_first_file() -> None:
    files = [_file("01", 5000.0), _file("02", 100.0), _file("03", 300.0)]
    report = eval_stt.Report(files=files)
    assert report.cold_stt_ms == 5000.0
    assert report.stt_ms == 400.0
    assert report.median_stt_ms == 200.0


def test_report_single_file_is_cold_only() -> None:
    report = eval_stt.Report(files=[_file("01", 5000.0)])
    assert (report.cold_stt_ms, report.stt_ms, report.median_stt_ms) == (5000.0, 0.0, None)


def test_report_no_files_has_no_timing() -> None:
    report = eval_stt.Report()
    assert (report.cold_stt_ms, report.stt_ms, report.median_stt_ms) == (None, 0.0, None)


# endregion

# endregion

# region Public API

# region normalise


def test_normalise_case_punctuation_umlauts() -> None:
    assert normalise("Gestern, ICH bin ÜBER die Straße!? - ok") == [
        "gestern",
        "ich",
        "bin",
        "über",
        "die",
        "straße",
        "ok",
    ]


# endregion

# region parse_reference


def test_parse_reference_brackets_give_spans() -> None:
    ref = parse_reference("Gestern [habe] ich ins Kino [gegeht].")
    assert ref.words == ["gestern", "habe", "ich", "ins", "kino", "gegeht"]
    assert ref.mistakes == [(1, 2), (5, 6)]


def test_parse_reference_multi_word_mistake() -> None:
    assert parse_reference("Ich [habe gegangen] heute").mistakes == [(1, 3)]


@pytest.mark.parametrize("text", ["Ich [habe", "Ich habe]", "Ich [[habe]]", "Ich [] habe", "[ ]", ""])
def test_parse_reference_malformed_raises(text: str) -> None:
    with pytest.raises(MalformedBracketsError):
        parse_reference(text)


# endregion

# region align


def test_align_identical_zero_edits() -> None:
    assert align(["a", "b"], ["a", "b"]) == (0, [True, True])


def test_align_substitution_deletion_insertion() -> None:
    assert align(["a", "b", "c"], ["a", "x", "c"]) == (1, [True, False, True])
    assert align(["a", "b", "c"], ["a", "c"]) == (1, [True, False, True])
    assert align(["a", "c"], ["a", "b", "c"]) == (1, [True, True])


def test_align_empty_hypothesis_all_deleted() -> None:
    assert align(["a", "b"], []) == (2, [False, False])


# endregion

# region list_audio


def test_list_audio_sorted_audio_only_missing_folder_empty(tmp_path: Path) -> None:
    for name in ("02.WAV", "01.mp3", "01.txt", "notes.md"):
        (tmp_path / name).write_bytes(b"")
    assert [p.name for p in eval_stt.list_audio(tmp_path)] == ["01.mp3", "02.WAV"]
    assert eval_stt.list_audio(tmp_path / "missing") == []


# endregion

# region evaluate


def test_evaluate_mistake_kept_survives(tmp_path: Path) -> None:
    _pair(tmp_path, "01", "Gestern [habe] ich ins Kino [gegeht].")
    fake = FakeTranscriber(elapsed_ms=120.0)
    fake.queue("Gestern habe ich ins Kino gegeht")
    report = evaluate(tmp_path, fake)
    (result,) = report.files
    assert (result.survived, result.total, result.wer, result.stt_ms) == (2, 2, 0.0, 120.0)
    assert fake.paths == [tmp_path / "01.wav"]


def test_evaluate_mistake_corrected_in_place_not_surviving(tmp_path: Path) -> None:
    # "gegangen" is wrongly spoken as "gegangen" -> the model fixed it; "habe" also reappears elsewhere.
    _pair(tmp_path, "01", "Ich [habe] gestern [gegangen] und habe gegessen")
    fake = FakeTranscriber()
    fake.queue("Ich bin gestern gegangen und habe gegessen")
    (result,) = evaluate(tmp_path, fake).files
    # "gegangen" survives; "habe" was replaced by "bin" even though "habe" appears later in the transcript.
    assert (result.survived, result.total) == (1, 2)
    assert result.wer == pytest.approx(1 / 7)


def test_evaluate_multi_word_mistake_needs_every_word(tmp_path: Path) -> None:
    _pair(tmp_path, "01", "Ich [habe gegangen] heute")
    fake = FakeTranscriber()
    fake.queue("Ich bin gegangen heute")
    (result,) = evaluate(tmp_path, fake).files
    assert (result.survived, result.total) == (0, 1)


def test_evaluate_wer_known_pair(tmp_path: Path) -> None:
    _pair(tmp_path, "01", "Das ist ein Test")
    fake = FakeTranscriber()
    fake.queue("das war Test heute")
    (result,) = evaluate(tmp_path, fake).files
    # ist->war (sub), ein deleted, heute inserted: 3 edits over 4 words
    assert result.wer == pytest.approx(0.75)
    assert result.total == 0


def test_evaluate_totals_across_files(tmp_path: Path) -> None:
    _pair(tmp_path, "01", "Ich [bin] da")
    _pair(tmp_path, "02", "Du [bist] da", audio="m4a")
    fake = FakeTranscriber(elapsed_ms=10.0)
    fake.queue("ich bin da", "du bin da")
    report = evaluate(tmp_path, fake)
    assert (report.survived, report.total) == (1, 2)
    assert report.wer == pytest.approx(1 / 6)


def test_evaluate_unpaired_malformed_failed_reported(tmp_path: Path) -> None:
    _pair(tmp_path, "01", "Ich [bin] da")
    (tmp_path / "02.wav").write_bytes(b"")
    _pair(tmp_path, "03", "Ich [bin da")
    _pair(tmp_path, "04", "Ich [bin] da")
    _pair(tmp_path, "05", "Ich [bin] da")
    (tmp_path / "05.mp3").write_bytes(b"")
    (tmp_path / "notes.md").write_text("ignored", encoding="utf-8")
    fake = FakeTranscriber()
    fake.queue("ich bin da", ModelError("boom"), "ich bin da")
    report = evaluate(tmp_path, fake)
    assert [f.name for f in report.files] == ["01", "05"]
    text = "\n".join(report.problems)
    assert "02.wav: no 02.txt" in text
    assert "03.txt: '[' without ']'" in text
    assert "04.wav: boom" in text
    assert "05.wav: ignored, 05.mp3 has the same number" in text


def test_evaluate_txt_without_audio_reported(tmp_path: Path) -> None:
    (tmp_path / "01.txt").write_text("Ich [bin] da", encoding="utf-8")
    report = evaluate(tmp_path, FakeTranscriber())
    assert report.files == []
    assert report.problems == ["01.txt: no audio file"]


def test_evaluate_not_a_folder_reported(tmp_path: Path) -> None:
    assert evaluate(tmp_path / "nope", FakeTranscriber()).problems == [f"{tmp_path / 'nope'}: not a folder"]


def test_evaluate_default_transcriber_is_faster_whisper(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _pair(tmp_path, "01", "Ich [bin] da")
    fake = FakeTranscriber()
    fake.queue("ich bin da")
    monkeypatch.setattr(eval_stt, "FasterWhisperTranscriber", lambda: fake)
    assert evaluate(tmp_path).total == 1


# endregion

# region format_report


def test_format_report_and_json_same_data(tmp_path: Path) -> None:
    _pair(tmp_path, "01", "Ich [bin] da")
    (tmp_path / "02.wav").write_bytes(b"")
    fake = FakeTranscriber(elapsed_ms=50.0)
    fake.queue("Ich bin dä")
    report = evaluate(tmp_path, fake)
    table = eval_stt.format_report(report)
    assert "01" in table
    assert "1/1" in table
    assert "TOTAL" in table
    assert "Ich bin dä" in table
    assert "Problems:" in table
    data = json.loads(eval_stt.to_json(report))
    assert data["files"][0]["transcript"] == "Ich bin dä"
    assert data["files"][0]["survived"] == 1
    assert data["total"] == {
        "survived": 1,
        "total": 1,
        "wer": pytest.approx(1 / 3),
        "stt_ms": 0.0,
        "median_stt_ms": None,
        "cold_stt_ms": 50.0,
    }
    assert data["problems"] == ["02.wav: no 02.txt"]


def test_format_report_no_problems_omits_section() -> None:
    assert "Problems" not in eval_stt.format_report(eval_stt.Report())


def test_format_report_marks_cold_file_and_shows_median(tmp_path: Path) -> None:
    _pair(tmp_path, "01", "Ich [bin] da")
    _pair(tmp_path, "02", "Ich [bin] da")
    _pair(tmp_path, "03", "Ich [bin] da")
    fake = FakeTranscriber(elapsed_ms=50.0)
    fake.queue("ich bin da", "ich bin da", "ich bin da")
    table = eval_stt.format_report(evaluate(tmp_path, fake))
    assert "left out of the STT ms total and median" in table
    assert "01*" in table
    assert "02*" not in table
    assert "STT median over 2 warm file(s): 50 ms" in table


def test_format_report_single_file_has_no_median(tmp_path: Path) -> None:
    _pair(tmp_path, "01", "Ich [bin] da")
    fake = FakeTranscriber()
    fake.queue("ich bin da")
    assert "median over" not in eval_stt.format_report(evaluate(tmp_path, fake))


# endregion

# endregion

# region CLI


def _patch_transcriber(monkeypatch: pytest.MonkeyPatch, fake: FakeTranscriber) -> None:
    monkeypatch.setattr(FasterWhisperTranscriber, "from_settings", staticmethod(lambda settings: fake))


def test_main_eval_stt_prints_table_and_writes_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _pair(tmp_path, "01", "Ich [bin] da")
    fake = FakeTranscriber()
    fake.queue("ich bin da")
    _patch_transcriber(monkeypatch, fake)
    out = tmp_path / "out.json"
    assert cli.main(["eval-stt", str(tmp_path), "--json", str(out)]) == 0
    assert "TOTAL" in capsys.readouterr().out
    assert json.loads(out.read_text(encoding="utf-8"))["total"]["survived"] == 1


def test_main_eval_stt_no_usable_pairs_exit_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "01.wav").write_bytes(b"")
    _patch_transcriber(monkeypatch, FakeTranscriber())
    assert cli.main(["eval-stt", str(tmp_path)]) == 1
    assert "no 01.txt" in capsys.readouterr().out


# endregion
