"""Test-wide safety: no test may read or clean the learner's real data, cache or configuration folders."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolate_user_folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point the settings folders at ``tmp_path`` so a ``Settings()`` built in a test never touches the real ones.

    The database path follows ``data_dir`` unless a test sets it, so it needs no variable of its own.
    """
    monkeypatch.setenv("FEHLERHEFT_CACHE_DIR", str(tmp_path / "_cache"))
    monkeypatch.setenv("FEHLERHEFT_DATA_DIR", str(tmp_path / "_data"))
    monkeypatch.setenv("FEHLERHEFT_CONFIG_DIR", str(tmp_path / "_config"))
