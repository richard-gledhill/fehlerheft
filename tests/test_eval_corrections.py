"""Tests for ``fehlerheft eval-corrections``.

Covers: NFR5, NFR6, FR7.1
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fakes import FakeChatModel

from fehlerheft import cli, eval_corrections
from fehlerheft.eval_corrections import (
    EvalDataError,
    EvalSentence,
    ExpectedMistake,
    Report,
    Seams,
    evaluate,
    format_markdown,
    format_report,
    load_eval_sentences,
    match_suggestions,
    normalise,
    to_json,
)
from fehlerheft.models import ModelError
from fehlerheft.review import Mistake, ReviewError

# region Test helpers

_DATA = """
[[sentences]]
id = "wo-01"
level = "A1"
sentence = "Heute ich gehe ins Kino."
corrected_sentences = ["Heute gehe ich ins Kino."]
[[sentences.mistakes]]
original_span = "ich gehe"
corrected_spans = ["gehe ich"]
category_key = "word_order"

[[sentences]]
id = "pa-01"
level = "A2"
sentence = "Ich habe nach Hause gegangen."
corrected_sentences = ["Ich bin nach Hause gegangen."]
[[sentences.mistakes]]
original_span = "habe"
corrected_spans = ["bin"]
category_key = "perfekt_auxiliary"

[[sentences]]
id = "ok-01"
level = "A1"
sentence = "Ich wohne in Berlin."
mistakes = []
"""


def _write(tmp_path: Path, text: str = _DATA) -> Path:
    path = tmp_path / "data.toml"
    path.write_text(text, encoding="utf-8")
    return path


def _mistake(original: str, corrected: str, sentence: str = "x", category: str = "word_order") -> Mistake:
    return Mistake(
        original_span=original,
        corrected_span=corrected,
        corrected_sentence=sentence,
        category_key=category,
        pattern_key=f"{category}-pattern",
        explanation_en="Because.",
        confidence=0.9,
    )


def _reply(*mistakes: Mistake) -> str:
    return json.dumps({"mistakes": [m.model_dump() for m in mistakes]})


_WO = _mistake("ich gehe", "gehe ich", "Heute gehe ich ins Kino.")
_PA = _mistake("habe", "bin", "Ich bin nach Hause gegangen.", "perfekt_auxiliary")
_EXTRA = _mistake("Kino", "Kinos", "Heute ich gehe ins Kinos.")
_INVENTED = _mistake("Berlin", "Bern", "Ich wohne in Bern.", "vocabulary")


class _Clock:
    """Advances by the next queued step (seconds) on every second reading, so each timed span is one step."""

    def __init__(self, spans_s: list[float]) -> None:
        self._spans = list(spans_s)
        self._now = 0.0
        self._start = True

    def __call__(self) -> float:
        if self._start:
            self._start = False
            return self._now
        self._start = True
        self._now += self._spans.pop(0)
        return self._now


def _run(
    tmp_path: Path, replies: list[str | Exception], models: tuple[str, ...] = ("m",), threshold: float = 0.7
) -> tuple[Report, FakeChatModel, list[EvalSentence]]:
    chat = FakeChatModel()
    chat.queue(*replies)
    sentences = load_eval_sentences(_write(tmp_path))
    report = evaluate(sentences, models, seams=Seams(chat=chat), threshold=threshold)
    return report, chat, sentences


def _item(sentence: str, spans: dict[str, list[str]], corrected: list[str] | None = None) -> EvalSentence:
    mistakes = tuple(ExpectedMistake(k, tuple(v), "word_order") for k, v in spans.items())
    return EvalSentence("t", "A1", sentence, mistakes, tuple(corrected or []))


# endregion

# region Public API

# region load_eval_sentences


def test_load_eval_sentences_valid_file_returns_sentences(tmp_path: Path) -> None:
    sentences = load_eval_sentences(_write(tmp_path))

    assert [s.id for s in sentences] == ["wo-01", "pa-01", "ok-01"]
    assert sentences[0].mistakes[0].corrected_spans == ("gehe ich",)


def test_load_eval_sentences_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(EvalDataError, match="Cannot read"):
        load_eval_sentences(tmp_path / "nope.toml")


@pytest.mark.parametrize(
    "text",
    [
        "not toml [",
        "sentences = [1]",
        '[[sentences]]\nid = "a"\nlevel = "A1"\nsentence = "x"\nmistakes = "no"',
        'other = 1\n[[sentences]]\nid = "a"',
        '[[sentences]]\nid = "a"\nlevel = "C2"\nsentence = "x"\nmistakes = []',
        '[[sentences]]\nid = "a"\nlevel = "A1"\nsentence = "x"\nmistakes = []\nextra = 1',
        '[[sentences]]\nid = "a"\nlevel = "A1"\nsentence = "x"\n[[sentences.mistakes]]\noriginal_span = "x"',
    ],
)
def test_load_eval_sentences_invalid_content_raises(tmp_path: Path, text: str) -> None:
    with pytest.raises(EvalDataError):
        load_eval_sentences(_write(tmp_path, text))


def test_load_eval_sentences_shipped_data_loads() -> None:
    path = Path(__file__).parent / "data" / "corrections_de.toml"

    assert len(load_eval_sentences(path)) >= 65


# endregion

# region normalise


def test_normalise_whitespace_punctuation_ignored_case_kept() -> None:
    assert normalise("  Gehe   ich. ") == normalise("Gehe ich")
    assert normalise("Gehe ich") != normalise("gehe ich")


# endregion

# region match_suggestions


def test_match_suggestions_span_equal_after_normalising_matches() -> None:
    item = _item("Heute ich gehe ins Kino.", {"ich gehe": ["gehe ich"]})

    result = match_suggestions(item, [_mistake("ich gehe", " gehe  ich!")])

    assert result.suggestions[0].matched
    assert result.expected_found == 1


_SP01 = "Ich sehe einen hund im Park."


def test_match_suggestions_case_only_fix_matches() -> None:
    item = _item(_SP01, {"hund": ["Hund"]})

    assert match_suggestions(item, [_mistake("hund", "Hund")]).expected_found == 1


def test_match_suggestions_wrong_case_change_unmatched() -> None:
    item = _item(_SP01, {"hund": ["Hund"]})

    result = match_suggestions(item, [_mistake("einen hund", "Einen hund")])

    assert not result.suggestions[0].matched


def test_match_suggestions_punctuation_only_change_unmatched() -> None:
    item = _item(_SP01, {"hund": ["Hund"]})

    assert match_suggestions(item, [_mistake("hund", "hund.")]).expected_found == 0


def test_match_suggestions_sentence_start_capital_tolerated() -> None:
    item = _item("heute gehe ich ins Kino.", {"heute": ["Heute"]})

    assert match_suggestions(item, [_mistake("heute", "Heute")]).expected_found == 1
    # Only the first letter of a region at the start may differ.
    assert match_suggestions(item, [_mistake("heute", "HEUTE")]).expected_found == 0


def test_match_suggestions_capital_difference_inside_sentence_not_tolerated() -> None:
    item = _item("Ich sehe einen Hund im park.", {"park": ["Park"]})

    assert match_suggestions(item, [_mistake("park", "park")]).expected_found == 0
    assert match_suggestions(item, [_mistake("park", "Park")]).expected_found == 1


def test_match_suggestions_corrected_sentence_case_sensitive() -> None:
    item = _item(_SP01, {"hund": ["Hund"]}, ["Ich sehe einen Hund im Park."])

    # The span is wrong, so only the corrected sentence can match; it must agree in case.
    assert match_suggestions(item, [_mistake("hund", "Hunde", "Ich sehe einen hund im Park.")]).expected_found == 0
    assert match_suggestions(item, [_mistake("hund", "Hunde", "ich sehe einen Hund im Park.")]).expected_found == 1


def test_match_suggestions_no_op_overlapping_expected_span_unmatched() -> None:
    item = _item("Heute ich gehe ins Kino.", {"ich gehe": ["gehe ich"]}, ["Heute gehe ich ins Kino."])

    result = match_suggestions(item, [_mistake("ich gehe", "ich gehe", "Heute gehe ich ins Kino.")])

    assert not result.suggestions[0].matched


def test_match_suggestions_original_span_not_in_sentence_unmatched() -> None:
    item = _item("Heute ich gehe ins Kino.", {"ich gehe": ["gehe ich"]})

    assert match_suggestions(item, [_mistake("du gehst", "gehe ich")]).expected_found == 0


def test_match_suggestions_original_span_in_other_case_still_located() -> None:
    # The model wrote "Ich Gehe" for "ich gehe": located case-insensitively, but its fix is still compared as written.
    item = _item("Heute ich gehe ins Kino.", {"ich gehe": ["gehe ich"]})

    assert match_suggestions(item, [_mistake("Ich Gehe", "gehe ich")]).expected_found == 1
    assert match_suggestions(item, [_mistake("Ich Gehe", "Gehe ich")]).expected_found == 0


def test_match_suggestions_original_span_in_other_case_far_from_expected_unmatched() -> None:
    item = _item("Ich fahre mit dem Bus und du fährst mit dem BUS.", {"du fährst": ["du fährst"]})

    assert match_suggestions(item, [_mistake("ICH FAHRE", "du fährst")]).expected_found == 0


def test_match_suggestions_any_accepted_span_matches() -> None:
    item = _item("Ich habe Hunger gehabt.", {"habe": ["hatte", "habe gehabt"]})

    assert match_suggestions(item, [_mistake("habe", "hatte")]).expected_found == 1


def test_match_suggestions_each_expected_matched_once() -> None:
    item = _item("Heute ich gehe ins Kino.", {"ich gehe": ["gehe ich"]})

    result = match_suggestions(item, [_mistake("ich gehe", "gehe ich"), _mistake("ich gehe", "gehe ich")])

    assert [s.matched for s in result.suggestions] == [True, False]
    assert result.expected_found == 1


def test_match_suggestions_wrong_span_unmatched() -> None:
    item = _item("Heute ich gehe ins Kino.", {"ich gehe": ["gehe ich"]})

    assert match_suggestions(item, [_mistake("Kino", "Kinos")]).expected_found == 0


def test_match_suggestions_corrected_sentence_with_overlapping_span_matches() -> None:
    item = _item("Heute ich gehe ins Kino.", {"ich gehe": ["gehe ich"]}, ["Heute gehe ich ins Kino."])

    result = match_suggestions(item, [_mistake("Heute ich gehe", "Heute gehe ich", "Heute gehe ich ins Kino.")])

    assert result.suggestions[0].matched


def test_match_suggestions_corrected_sentence_without_overlap_unmatched() -> None:
    item = _item("Heute ich gehe ins Kino.", {"ich gehe": ["gehe ich"]}, ["Heute gehe ich ins Kino."])

    result = match_suggestions(item, [_mistake("Kino", "Kino", "heute gehe ich ins kino")])

    assert not result.suggestions[0].matched


def test_match_suggestions_corrected_sentence_span_not_in_sentence_unmatched() -> None:
    item = _item("Heute ich gehe ins Kino.", {"ich gehe": ["gehe ich"]}, ["Heute gehe ich ins Kino."])

    result = match_suggestions(item, [_mistake("gehst du", "gehst ich", "Heute gehe ich ins Kino.")])

    assert not result.suggestions[0].matched


def test_match_suggestions_correct_sentence_suggestion_unmatched() -> None:
    result = match_suggestions(_item("Ich wohne hier.", {}), [_mistake("hier", "da")])

    assert not result.suggestions[0].matched


def test_match_suggestions_corrected_span_aimed_at_other_mistake_unmatched() -> None:
    # Two mistakes: the fix "bin" is right for "habe", but the suggestion points at "Hunger", so it must not match.
    item = _item(
        "Ich habe nach Hause gegangen und Hunger gehabt.",
        {"habe": ["bin"], "gegangen": ["gegangen"]},
    )

    result = match_suggestions(item, [_mistake("Hunger", "bin")])

    assert not result.suggestions[0].matched
    assert result.expected_found == 0


_TW01 = "Gestern ich habe mit meine Mutter telefoniert."
_TW02 = "Ich habe mit der Zug nach Wien gefahren."


def test_match_suggestions_wider_span_same_fix_matches() -> None:
    item = _item(_TW01, {"ich habe": ["habe ich"], "meine Mutter": ["meiner Mutter"]})

    result = match_suggestions(item, [_mistake("Gestern ich habe", "Gestern habe ich")])

    assert result.suggestions[0].matched
    assert result.expected_found == 1


def test_match_suggestions_narrower_span_same_fix_matches() -> None:
    item = _item(_TW02, {"habe": ["bin"], "der Zug": ["dem Zug"]})

    result = match_suggestions(item, [_mistake("der", "dem")])

    assert result.suggestions[0].matched
    assert result.suggestions[0].matched_category == "word_order"


def test_match_suggestions_wider_span_wrong_fix_unmatched() -> None:
    item = _item(_TW01, {"ich habe": ["habe ich"]})

    assert match_suggestions(item, [_mistake("Gestern ich habe", "Gestern ich hatte")]).expected_found == 0


def test_match_suggestions_narrower_span_wrong_fix_unmatched() -> None:
    item = _item(_TW02, {"der Zug": ["dem Zug"]})

    assert match_suggestions(item, [_mistake("der", "den")]).expected_found == 0


def test_match_suggestions_wider_span_changing_more_unmatched() -> None:
    # The suggestion also rewrites a word the expected fix leaves alone, so the union text differs.
    item = _item(_TW01, {"ich habe": ["habe ich"]})

    assert match_suggestions(item, [_mistake("Gestern ich habe", "Heute habe ich")]).expected_found == 0


def test_match_suggestions_repeated_word_uses_occurrence_at_expected_span() -> None:
    # "der" occurs first in "Der Hund" (not the mistake) and again in "der Mann", the expected span.
    item = _item("Der Hund sieht der Mann.", {"der Mann": ["den Mann"]})

    result = match_suggestions(item, [_mistake("der", "den")])

    assert result.suggestions[0].matched


def test_match_suggestions_repeated_span_overlaps_at_later_occurrence() -> None:
    # "ich" first occurs as "Ich" at the start (far from the mistake); the exact-span rule must look further on.
    item = _item("Ich sehe, dass ich gehen muss.", {"ich gehen": ["ich gehe"]})

    assert match_suggestions(item, [_mistake("ich", "ich gehe")]).expected_found == 1
    assert match_suggestions(item, [_mistake("sehe", "ich gehe")]).expected_found == 0


def test_match_suggestions_repeated_expected_span_matched_at_second_occurrence() -> None:
    # The expected span "er hat" occurs twice; the suggestion overlaps only the second one.
    item = _item("Er hat Hunger und er hat Durst gehabt.", {"er hat": ["er hatte"]})

    assert match_suggestions(item, [_mistake("hat Durst", "hatte Durst")]).expected_found == 1
    assert match_suggestions(item, [_mistake("Durst", "Durst gehabt")]).expected_found == 0


def test_match_suggestions_empty_expected_span_unmatched() -> None:
    item = _item(_TW01, {"": ["habe ich"]})

    assert match_suggestions(item, [_mistake("ich habe", "habe ich")]).expected_found == 0


def test_match_suggestions_wider_fix_matches_one_expected_only_once() -> None:
    item = _item(_TW01, {"ich habe": ["habe ich"]})

    result = match_suggestions(item, [_mistake("Gestern ich habe", "Gestern habe ich"), _mistake("ich", "habe")])

    assert [s.matched for s in result.suggestions] == [True, False]


def test_match_suggestions_two_mistakes_each_matched_at_own_place() -> None:
    item = _item("Ich habe nach Hause gehen und Hunger.", {"habe": ["bin"], "gehen": ["gegangen"]})

    result = match_suggestions(item, [_mistake("gehen", "gegangen"), _mistake("habe", "bin")])

    assert [s.matched for s in result.suggestions] == [True, True]
    assert result.expected_found == 2


# endregion

# region evaluate


def test_evaluate_reviews_with_shipped_prompt_without_context(tmp_path: Path) -> None:
    _, chat, sentences = _run(tmp_path, [_reply(), _reply(), _reply()])

    system = chat.calls[0].messages[0]["content"]
    assert "Focus patterns for this session" in system
    assert "None for this session" in system
    assert chat.calls[0].messages[-1] == {"role": "user", "content": sentences[0].sentence}


def test_evaluate_suggestion_without_pattern_key_dropped_and_counted(tmp_path: Path) -> None:
    keyless = _mistake("ich gehe", "gehe ich", "Heute gehe ich ins Kino.").model_copy(update={"pattern_key": ""})

    report, _, sentences = _run(tmp_path, [_reply(keyless), _reply(), _reply()])

    assert report.models[0].suggestions == []
    assert report.models[0].dropped_pattern == 1
    assert report.dropped_pattern == 1
    assert "dropped for an empty pattern key (lower recall): 1" in format_report(report)
    assert "all models: 1" in format_report(report)
    assert "all models: 1" in format_markdown(report, sentences)
    assert json.loads(to_json(report))["models"][0]["summary"]["dropped_pattern"] == 1


def test_evaluate_scores_precision_recall_false_positives(tmp_path: Path) -> None:
    report, _, _ = _run(tmp_path, [_reply(_WO, _EXTRA), _reply(), _reply(_INVENTED)])

    model = report.models[0]
    assert (len(model.suggestions), model.matched) == (3, 1)
    assert model.precision == pytest.approx(1 / 3)
    assert (model.expected_found, model.expected) == (1, 2)
    assert model.recall == pytest.approx(0.5)
    assert (model.false_positives, model.correct_reviewed) == (1, 1)
    assert model.false_positive_rate == pytest.approx(1.0)


def test_evaluate_per_category_recall(tmp_path: Path) -> None:
    report, _, _ = _run(tmp_path, [_reply(_WO), _reply(), _reply()])

    assert report.models[0].categories == {"perfekt_auxiliary": (0, 1), "word_order": (1, 1)}


def test_evaluate_counts_errors_without_stopping(tmp_path: Path) -> None:
    report, _, _ = _run(tmp_path, [ReviewError("bad json"), "not json", _reply()])

    model = report.models[0]
    assert model.errors == 2
    assert model.correct_reviewed == 1
    assert model.recall == 0.0
    assert report.has_results


def test_evaluate_all_reviews_fail_has_no_results(tmp_path: Path) -> None:
    report, _, _ = _run(tmp_path, [ModelError("down")] * 3)

    assert not report.has_results


def test_evaluate_timing_with_injected_clock(tmp_path: Path) -> None:
    chat = FakeChatModel()
    chat.queue(_reply(), _reply(), _reply())
    sentences = load_eval_sentences(_write(tmp_path))

    report = evaluate(sentences, ["m"], seams=Seams(chat=chat, clock=_Clock([5.0, 1.0, 3.0])))

    model = report.models[0]
    assert model.cold_ms == pytest.approx(5000)
    assert model.warm_ms == [pytest.approx(1000), pytest.approx(3000)]
    assert model.total_ms == pytest.approx(9000)
    assert model.estimate_ms == pytest.approx(2000 * eval_corrections.ESTIMATE_TURNS)


def test_evaluate_two_models_unloaded_in_order(tmp_path: Path) -> None:
    report, chat, _ = _run(tmp_path, [_reply()] * 6, models=("a", "b"))

    assert [m.model for m in report.models] == ["a", "b"]
    assert [call.model for call in chat.calls] == ["a"] * 3 + ["b"] * 3
    assert chat.unloaded == ["a", "b"]


def test_evaluate_unload_failure_recorded_as_problem(tmp_path: Path) -> None:
    class _Failing(FakeChatModel):
        def unload(self, model: str) -> None:
            raise ModelError("stuck")

    chat = _Failing()
    chat.queue(_reply(), _reply(), _reply())

    report = evaluate(load_eval_sentences(_write(tmp_path)), ["m"], seams=Seams(chat=chat))

    assert report.models[0].problems == ["could not unload m: stuck"]


def test_evaluate_threshold_passed_to_review(tmp_path: Path) -> None:
    low = _mistake("ich gehe", "gehe ich").model_copy(update={"confidence": 0.5})
    report, _, _ = _run(tmp_path, [_reply(low), _reply(), _reply()], threshold=0.9)

    assert report.models[0].suggestions == []


def test_evaluate_think_off_by_default(tmp_path: Path) -> None:
    report, chat, _ = _run(tmp_path, [_reply(), _reply(), _reply()])

    assert {call.think for call in chat.calls} == {False}
    assert report.has_results


def test_evaluate_think_level_passed_to_review(tmp_path: Path) -> None:
    chat = FakeChatModel()
    chat.queue(_reply(), _reply(), _reply())

    evaluate(load_eval_sentences(_write(tmp_path)), ["m"], think="medium", seams=Seams(chat=chat))

    assert {call.think for call in chat.calls} == {"medium"}


def test_evaluate_invalid_threshold_reports_problem(tmp_path: Path) -> None:
    report, chat, _ = _run(tmp_path, [], threshold=2.0)

    assert report.models == []
    assert "--threshold" in report.problems[0]
    assert chat.calls == []


def test_evaluate_empty_data_reports_problem() -> None:
    assert evaluate([], ["m"], seams=Seams(chat=FakeChatModel())).problems


@pytest.mark.ollama
def test_evaluate_three_sentences_against_real_ollama() -> None:
    name = os.environ.get("FEHLERHEFT_TEST_MODEL")
    if not name:
        pytest.skip("FEHLERHEFT_TEST_MODEL is not set; name an Ollama model already pulled")
    data = load_eval_sentences(Path(__file__).parent / "data" / "corrections_de.toml")[:3]

    report = evaluate(data, [name])

    assert report.has_results
    assert len(report.models[0].sentences) == 3


# endregion

# region format_report


def test_format_report_shows_numbers_and_labels(tmp_path: Path) -> None:
    report, _, _ = _run(tmp_path, [_reply(_WO, _EXTRA), _reply(), _reply()])

    text = format_report(report)

    assert "Model m" in text
    assert "lower bound" in text
    assert "recall: 1/2 expected mistakes found (50%)" in text
    assert "false positives on correct sentences: 0/1 (0%)" in text
    assert "recall word_order: 1/1" in text
    assert "estimated review time" in text


def test_reports_list_problems(tmp_path: Path) -> None:
    report, _, sentences = _run(tmp_path, [_reply()] * 3)
    report.problems.append("a | problem")

    assert "a | problem" in format_report(report)
    assert "a \\| problem" in format_markdown(report, sentences)


# endregion

# region format_markdown


def test_format_markdown_lists_only_unmatched_with_blank_judgement(tmp_path: Path) -> None:
    report, _, sentences = _run(tmp_path, [_reply(_WO, _EXTRA), _reply(), _reply()])

    text = format_markdown(report, sentences)

    assert "## Unmatched suggestions" in text
    assert "| Right? (y/n) |" in text
    rows = [line for line in text.splitlines() if line.startswith("| m |")]
    assert len(rows) == 1
    assert "Kino -> Kinos" in rows[0]
    assert "Heute ich gehe ins Kino." in rows[0]
    assert rows[0].endswith("|  |")


# endregion

# region to_json


def test_to_json_has_summary(tmp_path: Path) -> None:
    report, _, _ = _run(tmp_path, [_reply(_WO), _reply(), _reply()])

    data = json.loads(to_json(report))

    summary = data["models"][0]["summary"]
    assert summary["matched"] == 1
    assert summary["recall"] == pytest.approx(0.5)
    assert summary["estimate_turns"] == eval_corrections.ESTIMATE_TURNS


# endregion

# endregion

# region CLI


class _ManagedChat(FakeChatModel):
    """A fake that works as a context manager, as the command uses the real adapter (nothing to clean up)."""

    def __enter__(self) -> _ManagedChat:
        return self

    def __exit__(self, *exc_info: object) -> None:
        return None


def _patch_chat(monkeypatch: pytest.MonkeyPatch, replies: list[str | Exception]) -> FakeChatModel:
    chat = _ManagedChat()
    chat.queue(*replies)
    monkeypatch.setattr(eval_corrections, "OllamaChatModel", lambda *_a, **_k: chat)
    return chat


def test_main_eval_corrections_writes_reports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _patch_chat(monkeypatch, [_reply(_WO), _reply(_PA), _reply()])
    out, js = tmp_path / "r.md", tmp_path / "r.json"

    code = cli.main([
        "eval-corrections",
        "--data",
        str(_write(tmp_path)),
        "--model",
        "m",
        "--out",
        str(out),
        "--json",
        str(js),
    ])

    assert code == 0
    assert "recall: 2/2" in capsys.readouterr().out
    assert "## Unmatched suggestions" in out.read_text(encoding="utf-8")
    assert json.loads(js.read_text(encoding="utf-8"))["models"][0]["model"] == "m"


@pytest.mark.parametrize(("option", "expected"), [(None, False), ("off", False), ("on", True), ("high", "high")])
def test_main_eval_corrections_think_option_passed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, option: str | None, expected: bool | str
) -> None:
    chat = _patch_chat(monkeypatch, [_reply(), _reply(), _reply()])
    argv = ["eval-corrections", "--data", str(_write(tmp_path)), "--model", "m"]

    cli.main([*argv, *([] if option is None else ["--think", option])])

    assert {call.think for call in chat.calls} == {expected}


def test_main_eval_corrections_think_invalid_choice_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["eval-corrections", "--model", "m", "--think", "maybe"])
    assert exc.value.code == 2
    assert "--think" in capsys.readouterr().err


def test_main_eval_corrections_no_results_exit_nonzero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_chat(monkeypatch, [ModelError("down")] * 3)

    assert cli.main(["eval-corrections", "--data", str(_write(tmp_path)), "--model", "m"]) == 1


def test_main_eval_corrections_missing_data_clear_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["eval-corrections", "--data", str(tmp_path / "none.toml"), "--model", "m"])

    assert code == 2
    assert "--data" in capsys.readouterr().err


def test_main_eval_corrections_default_data_path_resolves_from_repo_root(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(Path(__file__).parent.parent)

    assert eval_corrections.DEFAULT_DATA_PATH.is_file()
    assert len(load_eval_sentences(eval_corrections.DEFAULT_DATA_PATH)) >= 65


def test_main_eval_corrections_default_data_path_other_cwd_exits_two(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)

    code = cli.main(["eval-corrections", "--model", "m"])

    assert code == 2
    assert "Run from the repository root or pass --data" in capsys.readouterr().err


# endregion
