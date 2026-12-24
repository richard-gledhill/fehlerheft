"""Tests for the built wheel.

Covers: no requirement ID; guards that the data files the review and the partner need ship inside the wheel
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest
from hatchling import build

ROOT = Path(__file__).parent.parent

# region Wheel contents


@pytest.fixture(scope="module")
def wheel_names(tmp_path_factory: pytest.TempPathFactory) -> set[str]:
    """Build the wheel in-process with the project's own build backend and list its files."""
    out = tmp_path_factory.mktemp("wheel")
    with pytest.MonkeyPatch.context() as patch:
        patch.chdir(ROOT)  # hatchling builds the project in the current directory
        name = build.build_wheel(str(out))
    with zipfile.ZipFile(out / name) as wheel:
        return set(wheel.namelist())


@pytest.mark.parametrize(
    "data_file",
    [
        "fehlerheft/languages/de/corrections.toml",
        "fehlerheft/languages/de/benchmark_baseline.toml",
        "fehlerheft/languages/de/categories.toml",
        "fehlerheft/languages/de/scenarios.toml",
        "fehlerheft/languages/de/voices.toml",
        "fehlerheft/languages/de/cues.toml",
        "fehlerheft/prompts/review.md",
        "fehlerheft/prompts/partner.md",
        "fehlerheft/web/templates/base.html",
        "fehlerheft/web/templates/index.html",
        "fehlerheft/web/templates/error.html",
        "fehlerheft/web/templates/_conversation.html",
        "fehlerheft/web/templates/_turn.html",
        "fehlerheft/web/templates/_flash.html",
        "fehlerheft/web/templates/session.html",
        "fehlerheft/web/templates/_sidebar.html",
        "fehlerheft/web/templates/_review_badge.html",
        "fehlerheft/web/templates/_icons.html",
        "fehlerheft/web/templates/_pattern_example.html",
        "fehlerheft/web/static/theme.js",
        "fehlerheft/web/static/htmx.min.js",
        "fehlerheft/web/static/style.css",
        "fehlerheft/web/static/ptt.js",
        "fehlerheft/web/static/patterns.js",
        "fehlerheft/web/templates/patterns.html",
        "fehlerheft/web/templates/_pattern_detail.html",
        "fehlerheft/web/static/README.md",
        "fehlerheft/web/static/fonts/inter-latin-wght-normal.woff2",
        "fehlerheft/web/static/fonts/inter-LICENSE",
        "fehlerheft/web/static/fonts/space-grotesk-latin-wght-normal.woff2",
        "fehlerheft/web/static/fonts/space-grotesk-LICENSE",
    ],
)
def test_wheel_contains_package_data(wheel_names: set[str], data_file: str) -> None:
    assert data_file in wheel_names


# endregion
