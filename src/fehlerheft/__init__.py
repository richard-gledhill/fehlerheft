"""Fehlerheft, a German speaking tutor with mistake memory."""

from __future__ import annotations

import logging
from importlib.metadata import version

__all__ = ["__version__"]

__version__ = version("fehlerheft")

logging.getLogger(__name__).addHandler(logging.NullHandler())
