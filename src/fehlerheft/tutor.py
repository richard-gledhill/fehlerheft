"""Tutor: the live conversation partner (FR1.2, FR1.3, FR1.4, FR3.3, FR4.1).

Builds the partner's system prompt from the learner's level, the scenario (or free chat), the recast setting and the
session's focus patterns, and asks the live model for the opening line, each reply and the help answers. It stores
nothing: the caller stores turns, with the ``llm_ms`` returned here.

The prompt text lives in ``prompts/partner.md``, split into named sections (see its header). The history sent to the
model is the session's turns in order: partner turns as ``assistant`` messages and learner turns as ``user``
messages. A learner turn is sent as the partner heard it (``text_heard``): an edit only changes the text the review
reads, never what the partner answered (SPEC.md §5.2). The opening request comes first, as the user message the
opening line answered, so the roles alternate from the start; consecutive turns of the same role are joined.
"""

from __future__ import annotations

import functools
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from importlib import resources
from string import Template
from typing import Literal

from fehlerheft.config import Settings
from fehlerheft.languages import LEVELS, Scenario
from fehlerheft.models import ChatMessage, ChatModel, ModelError
from fehlerheft.speech import plain_text
from fehlerheft.store import Pattern, Session, Turn

__all__ = [
    "HELP_KINDS",
    "HelpKind",
    "PartnerReply",
    "TutorError",
    "build_system_prompt",
    "help_reply",
    "opening_line",
    "reply",
]

# region Constants and types

_PROMPT_FILE = "partner.md"
_HEADER_COMMENT = re.compile(r"\A\s*<!--.*?-->\s*", re.DOTALL)
_SECTION_MARKER = re.compile(r"^<!-- section: (\w+) -->[ \t]*$", re.MULTILINE)
_MS_PER_S = 1000

HelpKind = Literal["slower", "simpler", "explain"]
"""A help command: repeat the last reply ``slower`` (speech only, no model), say it more ``simpler`` in German, or
``explain`` it in English."""

HELP_KINDS: tuple[HelpKind, ...] = ("slower", "simpler", "explain")
"""The help commands, in the order the conversation page shows them."""

_HELP_SECTIONS: dict[str, str] = {"explain": "help_explain", "simpler": "help_simpler"}


@dataclass(frozen=True)
class PartnerReply:
    """Text from the live model and how long the call took.

    Attributes:
        text: The model's reply, without surrounding whitespace; English is marked (see :mod:`fehlerheft.speech`).
        llm_ms: Milliseconds the model call took, stored as ``turn.llm_ms`` for a turn.
    """

    text: str
    llm_ms: int


# endregion

# region Errors


class TutorError(ModelError):
    """The live model's reply could not be used; the message says why."""


# endregion

# region Public API


def build_system_prompt(level: str, scenario: Scenario, recasts: bool, focus_patterns: Sequence[Pattern]) -> str:
    """Build the partner's system prompt.

    Args:
        level: The learner's level, one of :data:`~fehlerheft.languages.LEVELS`.
        scenario: The scenario, or free chat (``scenario.key`` is ``None``); its German role and setting are used.
        recasts: Whether the partner models the correct form in its replies (FR3.3).
        focus_patterns: The session's focus patterns (FR4.1); their descriptions and examples are given to the
            partner as forms to bring into the conversation, never as mistakes. Empty for no focus.

    Returns:
        The system prompt text.

    Raises:
        ValueError: ``level`` is not one of :data:`~fehlerheft.languages.LEVELS`.
    """
    _check_level(level)
    sections = _sections()
    focus = ""
    if focus_patterns:
        lines = "\n".join(f"- {p.description_en} (for example: „{p.example_correct}“)" for p in focus_patterns)
        focus = "\n" + Template(sections["focus"]).substitute(patterns=lines)
    return (
        Template(sections["system"])
        .substitute(
            level=level,
            role=scenario.role.strip(),
            setting=scenario.setting.strip(),
            scenario_rule=sections["free_chat" if scenario.is_free_chat else "scenario"],
            level_guidance=_one_line(sections[f"level_{level}"]),
            recast_rule=_one_line(sections["recasts_on" if recasts else "recasts_off"]),
            focus=focus,
        )
        .strip()
    )


def opening_line(
    chat_model: ChatModel,
    settings: Settings,
    session: Session,
    system_prompt: str,
    *,
    clock: Callable[[], float] = time.perf_counter,
) -> PartnerReply:
    """Ask the live model for the partner's first line, which the caller stores as partner turn 0.

    Args:
        chat_model: The live model's backend.
        settings: Settings; ``think`` is passed to the model.
        session: The session; its ``live_model`` answers.
        system_prompt: From :func:`build_system_prompt`.
        clock: Seconds counter used to time the call.

    Returns:
        The opening line and the model time.

    Raises:
        TutorError: The model returned an empty reply.
        ModelError: The backend failed.
    """
    messages: list[ChatMessage] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": _sections()["opening"]},
    ]
    return _ask(chat_model, settings, session.live_model, messages, clock)


def reply(
    chat_model: ChatModel,
    settings: Settings,
    session: Session,
    turns: Sequence[Turn],
    system_prompt: str,
    *,
    clock: Callable[[], float] = time.perf_counter,
) -> PartnerReply:
    """Ask the live model for the partner's reply to the learner's latest turn.

    Args:
        chat_model: The live model's backend.
        settings: Settings; ``think`` is passed to the model.
        session: The session; its ``live_model`` answers.
        turns: The session's turns so far, in order (as ``store.list_turns`` returns them); the last is the
            learner turn to answer.
        system_prompt: From :func:`build_system_prompt`.
        clock: Seconds counter used to time the call.

    Returns:
        The partner's reply and the model time.

    Raises:
        ValueError: There are no turns, or the last turn is not a learner turn.
        TutorError: The model returned an empty reply.
        ModelError: The backend failed.
    """
    ordered = sorted(turns, key=lambda t: t.idx)
    if not ordered or ordered[-1].role != "learner":
        msg = "The partner replies only to a learner turn, so the last turn must be the learner's."
        raise ValueError(msg)
    messages: list[ChatMessage] = [{"role": "system", "content": system_prompt}]
    if ordered[0].role == "partner":
        messages.append({"role": "user", "content": _sections()["opening"]})
    for turn in ordered:
        role = "assistant" if turn.role == "partner" else "user"
        # The partner's lines keep their English markers, so that the model goes on using them.
        text = (turn.spoken_text if turn.role == "partner" else turn.text_heard) or turn.text_final
        if messages[-1]["role"] == role:
            messages[-1] = {"role": role, "content": f"{messages[-1]['content']}\n{text}"}
        else:
            messages.append({"role": role, "content": text})
    return _ask(chat_model, settings, session.live_model, messages, clock)


def help_reply(
    chat_model: ChatModel,
    settings: Settings,
    session: Session,
    kind: HelpKind,
    last_partner_text: str,
    *,
    clock: Callable[[], float] = time.perf_counter,
) -> PartnerReply:
    """Answer a help command about the partner's last reply (FR1.4); the answer is not a turn.

    Args:
        chat_model: The live model's backend.
        settings: Settings; ``think`` is passed to the model.
        session: The session; its ``level`` sets the help's language level and its ``live_model`` answers.
        kind: ``explain`` (in English) or ``simpler`` (simpler German); ``slower`` needs no model, so it is refused.
        last_partner_text: The partner's last reply.
        clock: Seconds counter used to time the call.

    Returns:
        The help text and the model time.

    Raises:
        ValueError: ``kind`` is unknown, the session's level is invalid, or ``last_partner_text`` is empty.
        TutorError: The model returned an empty reply.
        ModelError: The backend failed.
    """
    if kind not in _HELP_SECTIONS:
        msg = f"Help kind must be one of {', '.join(HELP_KINDS)}, not {kind!r}."
        raise ValueError(msg)
    _check_level(session.level)
    if not last_partner_text.strip():
        msg = "There is no partner reply to help with."
        raise ValueError(msg)
    prompt = Template(_sections()[_HELP_SECTIONS[kind]]).substitute(level=session.level)
    messages: list[ChatMessage] = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": last_partner_text.strip()},
    ]
    return _ask(chat_model, settings, session.live_model, messages, clock)


# endregion

# region Helpers


@functools.cache
def _sections() -> dict[str, str]:
    """Return the prompt file's sections by name, header comment removed."""
    text = resources.files("fehlerheft").joinpath("prompts", _PROMPT_FILE).read_text(encoding="utf-8")
    parts = _SECTION_MARKER.split(_HEADER_COMMENT.sub("", text, count=1))
    # parts: [text before the first marker, name, body, name, body, ...]
    return {name: body.strip() for name, body in zip(parts[1::2], parts[2::2], strict=True)}


def _one_line(text: str) -> str:
    """Join a wrapped paragraph into one line, for a section that fills a numbered rule."""
    return " ".join(text.split())


def _check_level(level: str) -> None:
    if level not in LEVELS:
        msg = f"Level must be one of {', '.join(LEVELS)}, not {level!r}."
        raise ValueError(msg)


def _ask(
    chat_model: ChatModel,
    settings: Settings,
    model: str,
    messages: list[ChatMessage],
    clock: Callable[[], float],
) -> PartnerReply:
    start = clock()
    text = chat_model.chat(messages, model=model, keep_alive=settings.live_keep_alive, think=settings.think)
    llm_ms = round((clock() - start) * _MS_PER_S)
    if not plain_text(text).strip():
        msg = f"The live model {model} returned an empty reply."
        raise TutorError(msg)
    return PartnerReply(text.strip(), llm_ms)


# endregion
