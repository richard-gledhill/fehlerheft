"""Tests for settings loading and ``config --init``.

Covers: FR7, FR7.1, FR3.1, NFR1, NFR2
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from fehlerheft import cli, config
from fehlerheft.config import ConfigError, Settings, init_config, load_settings

# region Test helpers


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:

    for name in list(os.environ):
        if name.startswith("FEHLERHEFT_"):
            monkeypatch.delenv(name)


def _write(folder: Path, text: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / config.CONFIG_FILE).write_text(text, encoding="utf-8")


# endregion

# region Public API

# region load_settings


def test_load_settings_missing_file_uses_defaults(tmp_path: Path) -> None:
    s = load_settings(tmp_path)
    assert (s.live_model, s.review_model, s.think) == ("gemma4:12b", "gemma4:12b", False)
    assert (s.review_threshold, s.focus_count, s.mastery_threshold, s.recency_half_life_days) == (0.7, 3, 3, 14)
    assert (s.host, s.port, s.language) == ("127.0.0.1", 8765, "de")
    assert s.config_dir == tmp_path
    assert s.database_path == s.data_dir / "fehlerheft.db"


def test_load_settings_live_keep_alive_default_and_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert load_settings(tmp_path).live_keep_alive == "30m"
    monkeypatch.setenv("FEHLERHEFT_LIVE_KEEP_ALIVE", "soon")
    with pytest.raises(ConfigError):
        load_settings(tmp_path)


@pytest.mark.parametrize(("raw", "expected"), [("-1", -1), ("0", 0), ("30", 30), ("1h", "1h"), ("90s", "90s")])
def test_load_settings_live_keep_alive_bare_number_becomes_int(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raw: str, expected: str | int
) -> None:
    # Ollama rejects "-1" as a string ("missing unit in duration"), so a bare number must reach it as an int.
    monkeypatch.setenv("FEHLERHEFT_LIVE_KEEP_ALIVE", raw)
    value = load_settings(tmp_path).live_keep_alive
    assert value == expected
    assert type(value) is type(expected)


@pytest.mark.parametrize("raw", ["-5", "5x", "m"])
def test_load_settings_live_keep_alive_bad_value_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    monkeypatch.setenv("FEHLERHEFT_LIVE_KEEP_ALIVE", raw)
    with pytest.raises(ConfigError):
        load_settings(tmp_path)


def test_load_settings_live_keep_alive_toml_integer(tmp_path: Path) -> None:
    (tmp_path / "config.toml").write_text("live_keep_alive = -1\n", encoding="utf-8")
    assert load_settings(tmp_path).live_keep_alive == -1


@pytest.mark.parametrize("raw", ["true", "false"])
def test_load_settings_live_keep_alive_toml_bool_raises(tmp_path: Path, raw: str) -> None:
    (tmp_path / "config.toml").write_text(f"live_keep_alive = {raw}\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="not true or false"):
        load_settings(tmp_path)


def test_settings_live_keep_alive_bool_raises() -> None:
    with pytest.raises(ValueError, match="not true or false"):
        Settings(live_keep_alive=True)


def test_load_settings_audio_defaults_use_cache_and_data_dirs(tmp_path: Path) -> None:
    s = load_settings(tmp_path)
    assert s.max_recording_seconds == 60
    assert s.audio_work_dir == s.cache_dir / "audio"
    assert s.audio_keep_dir == s.data_dir / "audio"
    assert "fehlerheft" in s.cache_dir.parts


def test_load_settings_whisper_defaults(tmp_path: Path) -> None:
    s = load_settings(tmp_path)
    assert (s.whisper_model, s.whisper_device, s.whisper_compute_type) == ("large-v3-turbo", "cuda", "float16")


def test_load_settings_whisper_file_values_override(tmp_path: Path) -> None:
    _write(tmp_path, 'whisper_model = "small"\nwhisper_device = "cpu"\nwhisper_compute_type = "int8"\n')
    s = load_settings(tmp_path)
    assert (s.whisper_model, s.whisper_device, s.whisper_compute_type) == ("small", "cpu", "int8")


def test_load_settings_bad_whisper_device_rejected(tmp_path: Path) -> None:
    _write(tmp_path, 'whisper_device = "tpu"\n')
    with pytest.raises(ConfigError):
        load_settings(tmp_path)


@pytest.mark.parametrize(
    "text", ["max_recording_seconds = 4\n", "max_recording_seconds = 301\n", 'max_recording_seconds = "x"\n']
)
def test_load_settings_bad_recording_limit_rejected(tmp_path: Path, text: str) -> None:
    _write(tmp_path, text)
    with pytest.raises(ConfigError):
        load_settings(tmp_path)


@pytest.mark.parametrize("seconds", [5, 300])
def test_load_settings_recording_limit_bounds_accepted(tmp_path: Path, seconds: int) -> None:
    _write(tmp_path, f"max_recording_seconds = {seconds}\n")
    assert load_settings(tmp_path).max_recording_seconds == seconds


def test_load_settings_file_values_override_defaults(tmp_path: Path) -> None:
    _write(tmp_path, 'live_model = "other"\nport = 9000\nthink = "low"\ndatabase_path = "x.db"\n')
    s = load_settings(tmp_path)
    assert (s.live_model, s.port, s.think, s.database_path) == ("other", 9000, "low", Path("x.db"))


def test_load_settings_environment_overrides_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write(tmp_path, 'live_model = "from-file"\nport = 9000\n')
    monkeypatch.setenv("FEHLERHEFT_LIVE_MODEL", "from-env")
    s = load_settings(tmp_path)
    assert (s.live_model, s.port) == ("from-env", 9000)


@pytest.mark.parametrize(
    "text",
    [
        "port = 0\n",
        "review_threshold = 1.5\n",
        'language = "Deutsch"\n',
        "mastery_threshold = 0\n",
        "unknown_setting = 1\n",
        "port = \n",
    ],
)
def test_load_settings_bad_values_rejected(tmp_path: Path, text: str) -> None:
    _write(tmp_path, text)
    with pytest.raises(ConfigError):
        load_settings(tmp_path)


def test_load_settings_non_localhost_host_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write(tmp_path, 'host = "0.0.0.0"\n')
    with pytest.raises(ConfigError):
        load_settings(tmp_path)
    monkeypatch.setenv("FEHLERHEFT_HOST", "192.168.1.5")
    with pytest.raises(ConfigError):
        load_settings(tmp_path / "none")


# endregion

# region init_config


def test_init_config_writes_once_and_never_overwrites(tmp_path: Path) -> None:
    s = load_settings(tmp_path)
    assert init_config(s) == [tmp_path / "config.toml"]
    (tmp_path / "config.toml").write_text("port = 1234\n", encoding="utf-8")
    assert init_config(s) == []
    assert load_settings(tmp_path).port == 1234


def test_init_config_template_is_valid_and_all_defaults(tmp_path: Path) -> None:
    init_config(load_settings(tmp_path))
    assert load_settings(tmp_path).model_dump() == Settings(config_dir=tmp_path).model_dump()


def test_init_config_languages_copies_existing_packaged_files(tmp_path: Path) -> None:
    written = init_config(load_settings(tmp_path), languages=True)
    folder = tmp_path / "languages" / "de"
    assert folder / "categories.toml" in written
    assert (
        (folder / "categories.toml")
        .read_text(encoding="utf-8")
        .startswith(
            (Path(config.__file__).parent / "languages" / "de" / "categories.toml").read_text(encoding="utf-8")[:20]
        )
    )
    (folder / "categories.toml").write_text("edited", encoding="utf-8")
    init_config(load_settings(tmp_path), languages=True)
    assert (folder / "categories.toml").read_text(encoding="utf-8") == "edited"


def test_init_config_languages_copies_voices_file(tmp_path: Path) -> None:
    written = init_config(load_settings(tmp_path), languages=True)

    copy = tmp_path / "languages" / "de" / "voices.toml"
    packaged = Path(config.__file__).parent / "languages" / "de" / "voices.toml"
    assert copy in written
    assert copy.read_text(encoding="utf-8") == packaged.read_text(encoding="utf-8")


def test_init_config_languages_copies_cues_file(tmp_path: Path) -> None:
    written = init_config(load_settings(tmp_path), languages=True)

    copy = tmp_path / "languages" / "de" / "cues.toml"
    packaged = Path(config.__file__).parent / "languages" / "de" / "cues.toml"
    assert copy in written
    assert copy.read_text(encoding="utf-8") == packaged.read_text(encoding="utf-8")


def test_init_config_template_ignores_environment_variables(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FEHLERHEFT_LIVE_MODEL", "from-env")
    monkeypatch.setenv("FEHLERHEFT_OLLAMA_URL", "http://127.0.0.1:9")
    init_config(load_settings(tmp_path))
    text = (tmp_path / "config.toml").read_text(encoding="utf-8")
    assert "from-env" not in text
    assert "127.0.0.1:9" not in text
    assert '# live_model = "gemma4:12b"' in text


# endregion

# endregion

# region cli config


def test_main_config_prints_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(config.platformdirs, "user_config_dir", lambda *a, **k: str(tmp_path))
    assert cli.main(["config"]) == 0
    out = capsys.readouterr().out
    assert "live_model = gemma4:12b" in out
    assert str(tmp_path) in out
    assert "not found" in out


def test_main_config_init_writes_then_reports_existing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(config.platformdirs, "user_config_dir", lambda *a, **k: str(tmp_path))
    assert cli.main(["config", "--init", "--languages"]) == 0
    assert (tmp_path / "config.toml").is_file()
    assert "Wrote" in capsys.readouterr().out
    assert cli.main(["config", "--init"]) == 0
    assert "already exist" in capsys.readouterr().out


def test_main_config_languages_without_init_exits_two(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(config.platformdirs, "user_config_dir", lambda *a, **k: str(tmp_path))
    assert cli.main(["config", "--languages"]) == 2
    assert "--init" in capsys.readouterr().err


def test_main_bad_config_exits_two(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(config.platformdirs, "user_config_dir", lambda *a, **k: str(tmp_path))
    _write(tmp_path, "port = 0\n")
    assert cli.main(["config"]) == 2
    assert "Invalid settings" in capsys.readouterr().err


# endregion


# region tts settings


def test_settings_tts_defaults(tmp_path: Path) -> None:
    s = Settings(config_dir=tmp_path, data_dir=tmp_path / "data")
    assert (s.tts_url, s.tts_voice, s.tts_command, s.tts_start_timeout_s) == (
        "http://127.0.0.1:5000",
        "de_DE-thorsten-high",
        None,
        30,
    )
    assert s.voice_dir == tmp_path / "data" / "voices"


def test_load_settings_tts_file_values_override(tmp_path: Path) -> None:
    _write(
        tmp_path,
        'tts_url = "http://localhost:6000"\ntts_voice = "v"\nvoice_dir = "x"\ntts_command = ["a", "b"]\n'
        "tts_start_timeout_s = 5\n",
    )
    s = load_settings(tmp_path)
    assert (s.tts_url, s.tts_voice, s.voice_dir, s.tts_command, s.tts_start_timeout_s) == (
        "http://localhost:6000",
        "v",
        Path("x"),
        ["a", "b"],
        5,
    )


@pytest.mark.parametrize("url", ["http://example.com:11434", "http://10.0.0.2:11434", "ftp://127.0.0.1"])
def test_settings_non_loopback_ollama_url_rejected(tmp_path: Path, url: str) -> None:
    # NFR1: the live and review models must run on this computer.
    _write(tmp_path, f'ollama_url = "{url}"\n')
    with pytest.raises(ConfigError, match="ollama_url"):
        load_settings(tmp_path)


def test_settings_localhost_ollama_url_accepted(tmp_path: Path) -> None:
    _write(tmp_path, 'ollama_url = "http://localhost:11500"\n')
    assert load_settings(tmp_path).ollama_url == "http://localhost:11500"


@pytest.mark.parametrize("url", ["http://example.com:5000", "http://192.168.1.5:5000", "ftp://127.0.0.1", "127.0.0.1"])
def test_settings_non_loopback_tts_url_rejected(tmp_path: Path, url: str) -> None:
    _write(tmp_path, f'tts_url = "{url}"\n')
    with pytest.raises(ConfigError, match="tts_url"):
        load_settings(tmp_path)


def test_settings_malformed_tts_url_rejected(tmp_path: Path) -> None:
    _write(tmp_path, 'tts_url = "http://[::1"\n')
    with pytest.raises(ConfigError, match="tts_url"):
        load_settings(tmp_path)


def test_load_settings_bad_tts_timeout_rejected(tmp_path: Path) -> None:
    _write(tmp_path, "tts_start_timeout_s = 0\n")
    with pytest.raises(ConfigError):
        load_settings(tmp_path)


# endregion


# region origins


def test_settings_origin_variable_wins_over_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write(tmp_path, 'live_model = "a"\nreview_model = "b"\n')
    monkeypatch.setenv("FEHLERHEFT_LIVE_MODEL", "c")

    s = load_settings(tmp_path)

    assert (s.live_model, s.origin("live_model")) == ("c", "environment")
    assert (s.review_model, s.origin("review_model")) == ("b", "config.toml")
    assert s.origin("database_path") == "default"  # filled in, but by no one's choice


def test_settings_file_changed_after_load(tmp_path: Path) -> None:
    missing = load_settings(tmp_path)
    assert not missing.config_file_changed()

    _write(tmp_path, "port = 9000\n")
    loaded = load_settings(tmp_path)

    assert missing.config_file_changed()  # created since
    assert not loaded.config_file_changed()
    os.utime(loaded.config_file, ns=(1, 1))
    assert loaded.config_file_changed()


# endregion
