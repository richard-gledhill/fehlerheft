"""Tests for the live conversation partner: its prompt, opening line, replies and help commands.

Covers: FR1.2, FR1.3, FR1.4 (text), FR3.3, FR4.1
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Literal, cast

import pytest
from fakes import FakeChatModel

from fehlerheft.config import Settings
from fehlerheft.languages import LEVELS, Scenario, load_scenarios
from fehlerheft.models import ModelError
from fehlerheft.store import Pattern, Session, Turn
from fehlerheft.tutor import (
    HELP_KINDS,
    HelpKind,
    PartnerReply,
    TutorError,
    build_system_prompt,
    help_reply,
    opening_line,
    reply,
)

# region Test helpers

_SCENARIOS = {s.key: s for s in load_scenarios("de")}
_FREE_CHAT = _SCENARIOS[None]
_CAFE = _SCENARIOS["cafe"]
_MODEL = "live-model"
_PROMPT = "SYSTEM PROMPT"
_MISTAKE_WORDS = re.compile(r"mistake|error|wrong|correct|fehler|falsch", re.IGNORECASE)


def _pattern(key: str, description: str, example: str) -> Pattern:
    return Pattern(key, "perfekt_auxiliary", description, example, 3, 0, "2026-12-01T10:00:00", None)


_FOCUS = [
    _pattern("perfekt_sein_motion", "Perfekt with sein for verbs of movement", "Ich bin nach Berlin gefahren."),
    _pattern("dative_after_mit", "Dative after the preposition mit", "Ich fahre mit dem Bus."),
]


def _session(level: str = "A2") -> Session:
    return Session(1, "2026-12-19T10:00:00", None, level, "cafe", _MODEL, None, "active", None, None, None)


def _turn(idx: int, role: Literal["learner", "partner"], text: str, heard: str | None = None) -> Turn:
    text_heard = (heard if heard is not None else text) if role == "learner" else None
    return Turn(idx, 1, idx, role, text_heard, text, "typed", None, None, None, None, "2026-12-19T10:00:00")


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(config_dir=tmp_path, think=False)


def _clock(*readings: float) -> Callable[[], float]:
    values: Iterator[float] = iter(readings)
    return lambda: next(values)


def _focus_part(prompt: str) -> str:
    """Return the prompt from the focus heading to its end."""
    start = prompt.index("Forms to bring into the conversation")
    return prompt[start:]


# endregion

# region Public API

# region build_system_prompt


@pytest.mark.parametrize(
    ("level", "expected"),
    [
        ("A1", "beginner (A1)"),
        ("A2", "elementary (A2)"),
        ("B1", "intermediate (B1)"),
    ],
)
def test_build_system_prompt_level_guidance(level: str, expected: str) -> None:
    prompt = build_system_prompt(level, _CAFE, recasts=True, focus_patterns=[])

    assert f"level {level} (CEFR)" in prompt
    assert expected in prompt
    others = [f"({other})" for other in LEVELS if other != level]
    assert not any(other in prompt for other in others)


def test_build_system_prompt_lower_levels_keep_present_and_perfekt() -> None:
    for level in ("A1", "A2"):
        prompt = build_system_prompt(level, _CAFE, recasts=True, focus_patterns=[])
        assert "present tense" in prompt
        assert "Perfekt" in prompt
    assert "Konjunktiv II" in build_system_prompt("B1", _CAFE, recasts=True, focus_patterns=[])


def test_build_system_prompt_scenario_role_and_setting() -> None:
    prompt = build_system_prompt("A2", _CAFE, recasts=True, focus_patterns=[])

    assert f"Du bist {_CAFE.role}. {_CAFE.setting}" in prompt
    assert "Stay in your role" in prompt
    assert "free conversation" not in prompt


def test_build_system_prompt_free_chat() -> None:
    prompt = build_system_prompt("A2", _FREE_CHAT, recasts=True, focus_patterns=[])

    assert f"Du bist {_FREE_CHAT.role}. {_FREE_CHAT.setting}" in prompt
    assert "free conversation" in prompt
    assert "Stay in your role" not in prompt


def test_build_system_prompt_one_question_german_only() -> None:
    prompt = build_system_prompt("A2", _CAFE, recasts=True, focus_patterns=[])

    assert "exactly one question" in prompt
    assert "Speak German only" in prompt
    assert "Use English only if the learner explicitly asks" in prompt


def test_build_system_prompt_goodbye_rule_asks_no_question() -> None:
    prompt = build_system_prompt("A1", _CAFE, recasts=True, focus_patterns=[])

    assert "If the learner says goodbye" in prompt
    assert '"Auf Wiedersehen", "Tschüss", "Tschau", "Bis bald"' in prompt
    assert "short goodbye in your role at the learner's level" in prompt
    assert "ask no question" in prompt


def test_build_system_prompt_recasts_on() -> None:
    prompt = build_system_prompt("A2", _CAFE, recasts=True, focus_patterns=[])

    assert "use the correct form naturally in your own reply" in prompt
    assert "Never point out what was wrong" in prompt
    assert "Do not correct the learner in any way" not in prompt


def test_build_system_prompt_recasts_off() -> None:
    prompt = build_system_prompt("A2", _CAFE, recasts=False, focus_patterns=[])

    assert "Do not correct the learner in any way" in prompt
    assert "use the correct form naturally" not in prompt


def test_build_system_prompt_focus_patterns_woven_in_unnamed() -> None:
    prompt = build_system_prompt("A2", _CAFE, recasts=True, focus_patterns=_FOCUS)

    focus = _focus_part(prompt)
    for pattern in _FOCUS:
        assert f"- {pattern.description_en} (for example: „{pattern.example_correct}“)" in focus
        assert pattern.pattern_key not in prompt
    assert "Never tell the learner what they are practising" in focus
    # The focus part presents forms to practise, never the learner's mistakes.
    assert not _MISTAKE_WORDS.search(focus)


def test_build_system_prompt_no_focus_patterns() -> None:
    prompt = build_system_prompt("A2", _CAFE, recasts=True, focus_patterns=[])

    assert "Forms to bring into the conversation" not in prompt
    assert prompt.endswith("ask no question. Do not start a new topic.")


def test_build_system_prompt_fully_filled() -> None:
    prompt = build_system_prompt("B1", _CAFE, recasts=False, focus_patterns=_FOCUS)

    assert "$" not in prompt
    assert "<!--" not in prompt


def test_build_system_prompt_invalid_level_raises() -> None:
    with pytest.raises(ValueError, match="Level must be one of"):
        build_system_prompt("C1", _CAFE, recasts=True, focus_patterns=[])


def test_build_system_prompt_custom_scenario_trimmed() -> None:
    scenario = Scenario("market", "At the market", " Ein Wochenmarkt. ", " eine Marktfrau ", ("A1",))

    prompt = build_system_prompt("A1", scenario, recasts=True, focus_patterns=[])

    assert "Du bist eine Marktfrau. Ein Wochenmarkt." in prompt


# endregion

# region opening_line


def test_opening_line_sends_prompt_and_opening_request(settings: Settings) -> None:
    chat = FakeChatModel()
    chat.queue("  Guten Morgen! Was möchten Sie trinken?\n")

    result = opening_line(chat, settings, _session(), _PROMPT, clock=_clock(1.0, 1.25))

    assert result == PartnerReply("Guten Morgen! Was möchten Sie trinken?", 250)
    call = chat.calls[0]
    assert call.model == _MODEL
    assert call.think is False
    assert call.schema is None
    assert [m["role"] for m in call.messages] == ["system", "user"]
    assert call.messages[0]["content"] == _PROMPT
    assert "first line" in call.messages[1]["content"]


def test_opening_line_empty_reply_raises(settings: Settings) -> None:
    chat = FakeChatModel()
    chat.queue("   ")

    with pytest.raises(TutorError, match="empty reply"):
        opening_line(chat, settings, _session(), _PROMPT)


def test_opening_line_model_error_propagates(settings: Settings) -> None:
    chat = FakeChatModel()
    chat.queue(ModelError("Ollama is not running"))

    with pytest.raises(ModelError, match="not running"):
        opening_line(chat, settings, _session(), _PROMPT)


# endregion

# region reply


def test_reply_history_in_order(settings: Settings) -> None:
    chat = FakeChatModel()
    chat.queue("Und was essen Sie dazu?")
    turns = [
        _turn(0, "partner", "Hallo! Was möchten Sie trinken?"),
        _turn(1, "learner", "Einen Kaffee, bitte."),
        _turn(2, "partner", "Gern. Mit Milch?"),
        _turn(3, "learner", "Ja, mit Milch."),
    ]

    result = reply(chat, settings, _session(), list(reversed(turns)), _PROMPT, clock=_clock(2.0, 2.5))

    assert result == PartnerReply("Und was essen Sie dazu?", 500)
    messages = chat.calls[0].messages
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "user", "assistant", "user"]
    assert messages[0]["content"] == _PROMPT
    assert "first line" in messages[1]["content"]
    assert [m["content"] for m in messages[2:]] == [t.text_final for t in turns]
    assert chat.calls[0].model == _MODEL
    assert chat.calls[0].think is False


def test_reply_learner_turn_sent_as_heard(settings: Settings) -> None:
    # An edit changes only text_final, which the review reads; the partner keeps what it heard.
    chat = FakeChatModel()
    chat.queue("Schön!")
    turns = [_turn(0, "partner", "Wie geht's?"), _turn(1, "learner", "Mir geht es gut.", heard="Mir geht es gut")]

    reply(chat, settings, _session(), turns, _PROMPT)

    assert chat.calls[0].messages[-1]["content"] == "Mir geht es gut"


def test_reply_consecutive_learner_turns_joined(settings: Settings) -> None:
    # A learner turn whose reply failed is kept, so two learner turns can follow each other.
    chat = FakeChatModel()
    chat.queue("Ach so!")
    turns = [_turn(0, "partner", "Hallo!"), _turn(1, "learner", "Hallo."), _turn(2, "learner", "Ich bin Anna.")]

    reply(chat, settings, _session(), turns, _PROMPT)

    messages = chat.calls[0].messages
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "user"]
    assert messages[-1]["content"] == "Hallo.\nIch bin Anna."


def test_reply_without_opening_line(settings: Settings) -> None:
    chat = FakeChatModel()
    chat.queue("Hallo!")

    reply(chat, settings, _session(), [_turn(0, "learner", "Hallo.")], _PROMPT)

    assert [m["role"] for m in chat.calls[0].messages] == ["system", "user"]


@pytest.mark.parametrize("turns", [[], [_turn(0, "partner", "Hallo!")]], ids=["no turns", "partner last"])
def test_reply_needs_learner_turn_last(settings: Settings, turns: list[Turn]) -> None:
    chat = FakeChatModel()

    with pytest.raises(ValueError, match="learner"):
        reply(chat, settings, _session(), turns, _PROMPT)
    assert chat.calls == []


def test_reply_empty_reply_raises(settings: Settings) -> None:
    chat = FakeChatModel()
    chat.queue("")

    with pytest.raises(TutorError, match="live-model"):
        reply(chat, settings, _session(), [_turn(0, "learner", "Hallo.")], _PROMPT)


def test_reply_passes_think_setting(tmp_path: Path) -> None:
    chat = FakeChatModel()
    chat.queue("Hallo!")

    reply(chat, Settings(config_dir=tmp_path, think="low"), _session(), [_turn(0, "learner", "Hallo.")], _PROMPT)

    assert chat.calls[0].think == "low"


def test_reply_passes_live_keep_alive_setting(tmp_path: Path) -> None:
    chat = FakeChatModel()
    chat.queue("Hallo!")

    reply(
        chat, Settings(config_dir=tmp_path, live_keep_alive="10m"), _session(), [_turn(0, "learner", "Hallo.")], _PROMPT
    )

    assert chat.calls[0].keep_alive == "10m"


def test_opening_line_passes_default_keep_alive(settings: Settings) -> None:
    chat = FakeChatModel()
    chat.queue("Hallo!")

    opening_line(chat, settings, _session(), _PROMPT)

    assert chat.calls[0].keep_alive == "30m"


# endregion

# region help_reply


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("explain", "Explain it in simple English"),
        ("simpler", "Say it again in simpler German"),
    ],
)
def test_help_reply_kinds(settings: Settings, kind: HelpKind, expected: str) -> None:
    chat = FakeChatModel()
    chat.queue(" Help text. ")

    result = help_reply(chat, settings, _session("A1"), kind, " Möchten Sie Kuchen? ", clock=_clock(0.0, 0.1234))

    assert result == PartnerReply("Help text.", 123)
    call = chat.calls[0]
    assert [m["role"] for m in call.messages] == ["system", "user"]
    system = call.messages[0]["content"]
    assert expected in system
    assert "level A1" in system
    assert "$" not in system
    assert call.messages[1]["content"] == "Möchten Sie Kuchen?"
    assert call.model == _MODEL
    assert call.think is False


def test_help_kinds_listed() -> None:
    assert HELP_KINDS == ("slower", "simpler", "explain")


def test_help_reply_unknown_kind_raises(settings: Settings) -> None:
    with pytest.raises(ValueError, match="Help kind"):
        help_reply(FakeChatModel(), settings, _session(), cast("HelpKind", "dance"), "Hallo!")


def test_help_reply_slower_needs_no_model_raises(settings: Settings) -> None:
    chat = FakeChatModel()

    with pytest.raises(ValueError, match="Help kind"):
        help_reply(chat, settings, _session(), "slower", "Hallo!")

    assert chat.calls == []


def test_help_reply_empty_partner_text_raises(settings: Settings) -> None:
    with pytest.raises(ValueError, match="no partner reply"):
        help_reply(FakeChatModel(), settings, _session(), "explain", "  ")


def test_help_reply_invalid_level_raises(settings: Settings) -> None:
    with pytest.raises(ValueError, match="Level must be one of"):
        help_reply(FakeChatModel(), settings, _session("C2"), "simpler", "Hallo!")


# endregion

# endregion
