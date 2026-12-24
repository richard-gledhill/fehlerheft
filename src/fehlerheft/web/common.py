"""Small helpers the route modules share: reading app state, rendering templates and spotting HTMX requests."""

from __future__ import annotations

import logging
from datetime import datetime
from functools import partial
from typing import Any

from fastapi import Request, Response
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException

from fehlerheft.config import Settings
from fehlerheft.languages import LanguageDataError, load_categories
from fehlerheft.store import Store
from fehlerheft.web.cues import cue_marker

__all__ = [
    "FRAGMENT_HEADER",
    "Refusal",
    "category_names",
    "format_local",
    "is_htmx",
    "render",
    "scenario_title",
    "settings_of",
    "store_of",
]

_logger = logging.getLogger(__name__)

FRAGMENT_HEADER = {"X-Fragment": "1"}
"""Marks a fragment the base layout must swap in even though its status is an error."""


class Refusal(HTTPException):
    """A refused request; ``detail`` is the message shown to the learner."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(status_code=status_code, detail=message)


def store_of(request: Request) -> Store:
    """Return the app's store."""
    store: Store = request.app.state.store
    return store


def settings_of(request: Request) -> Settings:
    """Return the app's settings."""
    settings: Settings = request.app.state.settings
    return settings


def category_names(request: Request) -> dict[str, str]:
    """The category names by key; empty, with the failure logged, if the categories cannot be loaded."""
    settings = settings_of(request)
    try:
        return {c.key: c.name for c in load_categories(settings.language, settings.language_override_dir)}
    except LanguageDataError:
        _logger.exception("Cannot load the categories; showing their keys")
        return {}


def scenario_title(titles: dict[str | None, str], key: str | None) -> str:
    """The scenario's title from ``titles``; its key when the scenario file no longer has it."""
    return titles.get(key, key or "Free chat")


def format_local(request: Request, moment: datetime | str, *, with_time: bool = False) -> str:
    """Format a time for the learner, in the zone of ``app.state.timezone`` (``None`` is the computer's own).

    Args:
        request: The request.
        moment: A time zone aware time, or one as the store keeps it (ISO 8601 text in UTC).
        with_time: Whether to add the time of day.

    Returns:
        ``20 Dec 2026``, or ``20 Dec 2026, 19:05`` with the time.
    """
    if isinstance(moment, str):
        moment = datetime.fromisoformat(moment)
    local = moment.astimezone(request.app.state.timezone)
    date = f"{local.day} {local:%b %Y}"
    return f"{date}, {local:%H:%M}" if with_time else date


def is_htmx(request: Request) -> bool:
    """Whether the request comes from HTMX (it then wants a fragment, not a page)."""
    return request.headers.get("hx-request") == "true"


def render(
    request: Request,
    name: str,
    context: dict[str, Any],
    status: int = 200,
    *,
    headers: dict[str, str] | None = None,
) -> Response:
    """Render a template with the app's Jinja environment.

    The context gets ``to_review_count``, which the sidebar calls for the Home badge. It is a function so that the store
    is queried only when a sidebar is drawn, not for fragments. It also gets ``with_cues``, which splits a turn's text
    after the words with a visual cue and reads the cue list only when a turn is drawn, once per response. Error pages
    do not come through here.
    """
    templates: Jinja2Templates = request.app.state.templates
    context = {
        **context,
        "to_review_count": partial(_to_review_count, request),
        "with_cues": cue_marker(settings_of(request)),
    }
    return templates.TemplateResponse(request, name, context, status_code=status, headers=headers)


def _to_review_count(request: Request) -> int:
    return sum(counts.review_state == "to_review" for counts in store_of(request).session_counts().values())
