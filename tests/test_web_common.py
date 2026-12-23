"""Tests for the helpers the route modules share.

Covers: FR9
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import cast

import pytest
from fastapi import Request

from fehlerheft.web.common import format_local

# region Test helpers


def _request(zone: timezone | None) -> Request:
    """Only what ``format_local`` reads: the app's time zone."""
    return cast(Request, SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(timezone=zone))))


# endregion

# region format_local


@pytest.mark.parametrize("moment", ["2026-12-20T23:05:00+00:00", datetime(2026, 12, 20, 23, 5, tzinfo=UTC)])
@pytest.mark.parametrize(("with_time", "shown"), [(False, "21 Dec 2026"), (True, "21 Dec 2026, 01:05")])
def test_format_local_converts_to_zone(moment: datetime | str, with_time: bool, shown: str) -> None:
    request = _request(timezone(timedelta(hours=2)))

    assert format_local(request, moment, with_time=with_time) == shown


def test_format_local_without_zone_uses_computer_zone() -> None:
    moment = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)

    assert format_local(_request(None), moment, with_time=True).endswith(f"{moment.astimezone():%H:%M}")


# endregion
