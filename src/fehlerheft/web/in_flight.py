"""Keeps Redo and session deletion apart from the requests still making a session's turns or audio (FR2, NFR8).

The opening line, a turn (its upload and transcription included), a retry, a help request and the review of a turn
count as in flight for their session from start to end. They may overlap each other, but not a Redo or a deletion of
the session, which would delete turns under them. The guard lives in this process, which is enough because one server process owns the database.
"""

from __future__ import annotations

import threading
from collections import Counter
from collections.abc import Callable, Coroutine, Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import Request, Response
from fastapi.routing import APIRoute

from fehlerheft.web.common import Refusal

__all__ = ["InFlight", "InFlightRoute"]


class InFlight:
    """The work in flight and the Redos and deletions running, by session id."""

    def __init__(self) -> None:
        """Start with nothing in flight."""
        self._lock = threading.Lock()
        self._working: Counter[int] = Counter()
        self._held: dict[int, str] = {}  # what a request for a held session is told

    @contextmanager
    def working(self, session_id: int) -> Iterator[None]:
        """Count one request as in flight for the session.

        Raises:
            Refusal: A Redo or a deletion is running for the session (409).
        """
        with self._lock:
            if session_id in self._held:
                raise Refusal(409, self._held[session_id])
            self._working[session_id] += 1
        try:
            yield
        finally:
            with self._lock:
                self._working[session_id] -= 1

    @contextmanager
    def redoing(self, session_id: int) -> Iterator[None]:
        """Hold the session for one Redo.

        Raises:
            Refusal: A request is in flight for the session, or it is already held (409).
        """
        busy = "The partner is still working. Redo your turn when the answer is there."
        with self._hold(session_id, busy, "Your last turn is being removed. Try again."):
            yield

    @contextmanager
    def deleting(self, session_id: int) -> Iterator[None]:
        """Hold the session while it is deleted.

        Raises:
            Refusal: A request is in flight for the session, or it is already held (409).
        """
        busy = "This session is still busy, so it was not deleted. Try again."
        with self._hold(session_id, busy, "This session is being deleted."):
            yield

    @contextmanager
    def _hold(self, session_id: int, busy: str, meanwhile: str) -> Iterator[None]:
        """Keep every other request off the session; ``busy`` refuses this one, ``meanwhile`` the later ones."""
        with self._lock:
            if self._working[session_id] or session_id in self._held:
                raise Refusal(409, busy)
            self._held[session_id] = meanwhile
        try:
            yield
        finally:
            with self._lock:
                del self._held[session_id]


class InFlightRoute(APIRoute):
    """A route with a ``session_id`` in its path whose whole request counts as in flight.

    It wraps the route handler, not the endpoint, so the count starts before FastAPI reads the upload.
    """

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        """Return FastAPI's handler, run inside :meth:`InFlight.working`.

        A session id that is not plain decimal digits answers 404: FastAPI would also read ``1.0``, ``+1`` or `` 1``
        as session 1, which would then not be counted.
        """
        handler = super().get_route_handler()

        async def counted(request: Request) -> Response:
            session_id = str(request.path_params.get("session_id", ""))
            if not (session_id.isascii() and session_id.isdigit()):
                msg = "That page does not exist."
                raise Refusal(404, msg)
            with request.app.state.in_flight.working(int(session_id)):
                return await handler(request)

        return counted
