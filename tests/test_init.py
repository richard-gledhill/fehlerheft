"""Tests for the package root.

Covers: PRD QU-4, NFR7
"""

from __future__ import annotations

import importlib.metadata
import logging
from pathlib import Path

import fehlerheft

LICENSE = Path(__file__).parent.parent / "LICENSE"


def test_version_matches_installed_metadata() -> None:
    assert fehlerheft.__version__ == importlib.metadata.version("fehlerheft")


def test_license_is_mit_for_richard_gledhill() -> None:
    text = LICENSE.read_text(encoding="utf-8")
    assert text.startswith("MIT License")
    assert "Richard Gledhill" in text


def test_package_logger_has_null_handler() -> None:
    handlers = logging.getLogger("fehlerheft").handlers
    assert any(isinstance(h, logging.NullHandler) for h in handlers)
