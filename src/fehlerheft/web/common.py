"""Small helpers the route modules share: reading app state, rendering templates and spotting HTMX requests."""

from __future__ import annotations

from functools import partial
from typing import Any

from fastapi import Request, Response
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException

from fehlerheft.config import Settings
from fehlerheft.store import Store

__all__ = ["FRAGMENT_HEADER", "Refusal", "is_htmx", "render", "settings_of", "store_of"]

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
    is queried only when a sidebar is drawn, not for fragments. Error pages do not come through here.
    """
    templates: Jinja2Templates = request.app.state.templates
    context = {**context, "to_review_count": partial(_to_review_count, request)}
    return templates.TemplateResponse(request, name, context, status_code=status, headers=headers)


def _to_review_count(request: Request) -> int:
    return sum(counts.review_state == "to_review" for counts in store_of(request).session_counts().values())
