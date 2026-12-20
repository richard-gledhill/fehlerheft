"""The local web app (FR9): FastAPI, Jinja2 templates and vendored HTMX, bound to ``127.0.0.1`` only (NFR1)."""

from __future__ import annotations

from fehlerheft.web.app import create_app, serve

__all__ = ["create_app", "serve"]
