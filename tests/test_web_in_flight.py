"""Tests for the guard that keeps Redo and deletion apart from requests in flight (routes: test_web_sessions, _deletion).

Covers: FR2, NFR8
"""

from __future__ import annotations

import pytest

from fehlerheft.web.common import Refusal
from fehlerheft.web.in_flight import InFlight

# region Public API


def test_in_flight_is_per_session() -> None:
    guard = InFlight()

    with guard.working(1), guard.redoing(2), guard.working(1):
        pass


def test_in_flight_releases_after_error() -> None:
    guard = InFlight()

    with pytest.raises(KeyError), guard.working(1):
        raise KeyError
    with pytest.raises(KeyError), guard.redoing(1):
        raise KeyError

    with guard.redoing(1):
        pass
    with guard.working(1):
        pass


def test_in_flight_refused_entry_leaves_holder_in_place() -> None:
    guard = InFlight()

    with guard.redoing(1):
        with pytest.raises(Refusal), guard.working(1):
            pass
        with pytest.raises(Refusal), guard.redoing(1):
            pass
        with pytest.raises(Refusal), guard.working(1):
            pass


def test_in_flight_deleting_refuses_work_and_redo() -> None:
    guard = InFlight()

    with guard.deleting(1):
        with pytest.raises(Refusal, match="being deleted"), guard.working(1):
            pass
        for enter in (guard.redoing, guard.deleting):
            with pytest.raises(Refusal), enter(1):
                pass

    with guard.working(1), pytest.raises(Refusal, match="not deleted"), guard.deleting(1):
        pass


# endregion
