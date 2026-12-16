"""Tests for the package root.

Covers: PRD QU-4, NFR7
"""

from __future__ import annotations

import logging

import fehlerheft


def test_version_is_non_empty_string() -> None:
    assert isinstance(fehlerheft.__version__, str)
    assert fehlerheft.__version__


def test_package_logger_has_null_handler() -> None:
    handlers = logging.getLogger("fehlerheft").handlers
    assert any(isinstance(h, logging.NullHandler) for h in handlers)
