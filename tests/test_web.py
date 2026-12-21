"""Tests for the web app foundation and the ``serve`` command.

Covers: FR2.2, FR7.1, FR9, NFR1, NFR2, NFR3, NFR4, NFR7
"""

from __future__ import annotations

import hashlib
import logging
import re
import socket
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import httpx
import pytest
from fakes import FakeChatModel, FakeTranscriber
from fastapi import FastAPI, Form, HTTPException, Request, Response, UploadFile
from fastapi.testclient import TestClient

from fehlerheft import audio, cli, config, doctor, services, web
from fehlerheft.store import Store, StoreError
from fehlerheft.web import app as web_app

# region Test helpers

PORT = 8765
LOCAL = f"http://127.0.0.1:{PORT}"
MESSAGE = "cannot open"


def _settings(tmp_path: Path) -> config.Settings:
    return config.Settings(
        port=PORT, config_dir=tmp_path / "config", data_dir=tmp_path / "data", cache_dir=tmp_path / "cache"
    )


def _app(tmp_path: Path, transcriber: FakeTranscriber | None = None) -> FastAPI:
    app = web.create_app(
        _settings(tmp_path), Store(tmp_path / "data" / "test.db"), FakeChatModel(), transcriber=transcriber
    )
    calls: list[str] = []
    app.state.upload_calls = calls

    @app.post("/upload")
    async def upload(file: UploadFile) -> dict[str, bool]:
        calls.append("upload")
        return {"ok": True}

    @app.post("/urlform")
    async def urlform(value: Annotated[str, Form()]) -> dict[str, str]:
        return {"value": value}

    @app.post("/probe")
    async def probe() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/boom")
    async def boom() -> None:
        raise HTTPException(status_code=409)

    @app.get("/crash")
    async def crash() -> None:
        msg = "unexpected"
        raise RuntimeError(msg)

    return app


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    return TestClient(_app(tmp_path), base_url=LOCAL, raise_server_exceptions=False)


# endregion

# region create_app


def test_create_app_start_page_renders(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert "<title>Fehlerheft</title>" in response.text
    assert "/static/htmx.min.js" in response.text


def test_create_app_state_holds_injected_parts(tmp_path: Path) -> None:
    chat = FakeChatModel()
    store = Store(tmp_path / "x.db")
    app = web.create_app(_settings(tmp_path), store, chat)
    assert app.state.store is store
    assert app.state.chat_model is chat


def test_create_app_fails_interrupted_reviews(tmp_path: Path) -> None:
    store = Store(tmp_path / "x.db")
    session = store.start_session(level="A2", scenario_key=None, live_model="m")
    store.end_session(session.id)
    store.set_session_status(session.id, "reviewing", expected="ended")
    web.create_app(_settings(tmp_path), store, FakeChatModel())
    failed = store.get_session(session.id)
    assert failed.status == "review_failed"
    assert failed.review_error == "interrupted"


def test_create_app_cleans_orphan_audio(tmp_path: Path) -> None:
    store = Store(tmp_path / "x.db")
    active = store.start_session(level="A2", scenario_key=None, live_model="m")
    ended = store.start_session(level="A2", scenario_key=None, live_model="m")
    store.end_session(ended.id)
    reviewing = store.start_session(level="A2", scenario_key=None, live_model="m")
    store.end_session(reviewing.id)
    store.set_session_status(reviewing.id, "reviewing", expected="ended")
    dirs = audio.AudioDirs(tmp_path / "work", tmp_path / "kept")
    for session_id in (active.id, ended.id, reviewing.id, 99):
        folder = dirs.work / f"session-{session_id}"
        folder.mkdir(parents=True)
        (folder / "rec-0123456789abcdef.wav").write_bytes(b"RIFF")

    web.create_app(_settings(tmp_path), store, FakeChatModel(), audio_dirs=dirs)

    assert sorted(p.name for p in dirs.work.iterdir()) == [f"session-{active.id}", f"session-{ended.id}"]


def test_create_app_static_htmx_served(client: TestClient) -> None:
    response = client.get("/static/htmx.min.js")
    assert response.status_code == 200
    assert "htmx" in response.text


def test_create_app_vendored_htmx_matches_recorded_sha256() -> None:
    static = Path(web_app.__file__).parent / "static"
    digest = hashlib.sha256((static / "htmx.min.js").read_bytes()).hexdigest()
    assert digest in (static / "README.md").read_text(encoding="utf-8")


def test_create_app_no_api_docs_exposed(client: TestClient) -> None:
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


# endregion

# region Host check


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
def test_host_check_local_names_with_port_allowed(tmp_path: Path, host: str) -> None:
    client = TestClient(_app(tmp_path), base_url=f"http://{host}:{PORT}")
    assert client.get("/").status_code == 200


@pytest.mark.parametrize("host", ["evil.example:8765", "127.0.0.1:9999", "127.0.0.1", "localhost.evil.example:8765"])
def test_host_check_foreign_host_rejected(tmp_path: Path, host: str) -> None:
    client = TestClient(_app(tmp_path), base_url=LOCAL)
    response = client.get("/", headers={"Host": host})
    assert response.status_code == 400


# endregion

# region Origin check


@pytest.mark.parametrize("origin", ["http://evil.example", "null", "http://127.0.0.1:9999", "https://127.0.0.1:8765"])
def test_origin_check_foreign_origin_on_post_rejected(client: TestClient, origin: str) -> None:
    response = client.post("/probe", headers={"Origin": origin})
    assert response.status_code == 403


@pytest.mark.parametrize("origin", [LOCAL, f"http://localhost:{PORT}"])
def test_origin_check_same_origin_on_post_allowed(client: TestClient, origin: str) -> None:
    assert client.post("/probe", headers={"Origin": origin}).status_code == 200


def test_origin_check_missing_origin_on_post_allowed(client: TestClient) -> None:
    assert client.post("/probe").status_code == 200


@pytest.mark.parametrize("method", ["put", "patch", "delete"])
def test_origin_check_other_state_changing_methods_rejected(client: TestClient, method: str) -> None:
    assert client.request(method, "/probe", headers={"Origin": "null"}).status_code == 403


def test_origin_check_foreign_origin_on_get_allowed(client: TestClient) -> None:
    assert client.get("/", headers={"Origin": "http://evil.example"}).status_code == 200


# endregion

# region Multipart size guard

MULTIPART = {"Content-Type": "multipart/form-data; boundary=x", "Origin": LOCAL}


def _oversize() -> dict[str, str]:
    return {**MULTIPART, "Content-Length": str(audio.MAX_UPLOAD_BYTES + 1)}


def test_guard_multipart_oversize_refused_before_read(tmp_path: Path) -> None:
    transcriber = FakeTranscriber()
    app = _app(tmp_path, transcriber)
    client = TestClient(app, base_url=LOCAL, raise_server_exceptions=False)
    session = app.state.store.start_session(level="A2", scenario_key=None, live_model="m")

    for path in (f"/sessions/{session.id}/turns", "/upload", "/sessions"):
        response = client.post(path, content=b"--x--", headers=_oversize())
        assert response.status_code == 413
        assert "too large" in response.text

    assert transcriber.paths == []
    assert app.state.upload_calls == []
    assert app.state.store.list_turns(session.id) == []
    assert not (tmp_path / "data" / "audio").exists()


def test_guard_multipart_at_limit_passes(tmp_path: Path) -> None:
    client = TestClient(_app(tmp_path), base_url=LOCAL, raise_server_exceptions=False)
    files = {"file": ("a.wav", b"abc", "audio/wav")}

    assert client.post("/upload", files=files, headers={"Origin": LOCAL}).status_code == 200


def test_guard_multipart_missing_length_refused(tmp_path: Path) -> None:
    app = _app(tmp_path)
    client = TestClient(app, base_url=LOCAL, raise_server_exceptions=False)

    response = client.post("/upload", content=iter([b"--x--"]), headers=MULTIPART)

    assert response.status_code == 411
    assert app.state.upload_calls == []


def test_guard_multipart_bad_length_refused(tmp_path: Path) -> None:
    client = TestClient(_app(tmp_path), base_url=LOCAL, raise_server_exceptions=False)

    response = client.post("/upload", content=b"--x--", headers={**MULTIPART, "Content-Length": "lots"})

    assert response.status_code == 400


def test_guard_urlencoded_form_not_size_checked(tmp_path: Path) -> None:
    client = TestClient(_app(tmp_path), base_url=LOCAL, raise_server_exceptions=False)
    big = {"Content-Type": "application/x-www-form-urlencoded", "Origin": LOCAL}

    response = client.post("/urlform", content=b"value=ok", headers=big)

    assert response.status_code == 200
    assert response.json() == {"value": "ok"}


# endregion

# region Error pages


def test_error_page_unknown_path_renders_404(client: TestClient) -> None:
    response = client.get("/nope")
    assert response.status_code == 404
    assert "That page does not exist." in response.text


def test_error_page_http_exception_uses_template(client: TestClient) -> None:
    response = client.get("/boom")
    assert response.status_code == 409
    assert "<h1>409</h1>" in response.text


def test_error_page_unhandled_exception_renders_500(client: TestClient) -> None:
    response = client.get("/crash")
    assert response.status_code == 500
    assert "Something went wrong inside Fehlerheft." in response.text
    assert "unexpected" not in response.text


def test_error_page_invalid_request_renders_422(tmp_path: Path) -> None:
    app = _app(tmp_path)

    @app.get("/number/{value}")
    async def number(value: int) -> dict[str, int]:
        return {"value": value}

    response = TestClient(app, base_url=LOCAL).get("/number/abc")
    assert response.status_code == 422
    assert "That request was not understood." in response.text


def test_error_page_autoescapes_templates(tmp_path: Path) -> None:
    app = _app(tmp_path)
    request_page = web_app._error_page

    @app.get("/escape")
    async def escape(request: Request) -> Response:
        return request_page(request, 400, "<script>alert(1)</script>")

    text = TestClient(app, base_url=LOCAL).get("/escape").text
    assert "<script>alert(1)</script>" not in text
    assert "&lt;script&gt;" in text


# endregion

# region serve


class _Runner:
    def __init__(self) -> None:
        self.args: tuple[str, int] | None = None
        self.app: FastAPI | None = None

    def __call__(self, app: FastAPI, host: str, port: int, on_started: Callable[[], None]) -> None:
        self.app, self.args = app, (host, port)
        on_started()


class _Tts:
    """A stand-in TtsServer handle that records stop calls."""

    def __init__(self, *, ours: bool, events: list[str] | None = None, error: Exception | None = None) -> None:
        self.started_by_us = ours
        self.stops = 0
        self.events = events if events is not None else []
        self.error = error

    def stop(self) -> None:
        self.events.append("tts.stop")
        if self.started_by_us:
            self.stops += 1
        if self.error is not None:
            raise self.error


class _Recording(FakeChatModel):
    """Records ``unload`` calls in a list it shares with a ``_Tts``."""

    def __init__(self, events: list[str]) -> None:
        super().__init__()
        self.events = events

    def unload(self, model: str) -> None:
        self.events.append(f"unload:{model}")
        super().unload(model)


def _ollama_up(settings: config.Settings) -> list[doctor.CheckResult]:
    return [doctor.CheckResult("Ollama", doctor.Status.OK, "up")]


def _serve(
    tmp_path: Path,
    *,
    chat: FakeChatModel | None = None,
    start_tts: Callable[[config.Settings], object] | None = None,
    runner: Callable[..., None] | None = None,
    check_ollama: Callable[[config.Settings], list[doctor.CheckResult]] = _ollama_up,
    no_tts: bool = False,
    opened: list[str] | None = None,
    port_in_use: Callable[[str, int], bool] = lambda host, port: False,
) -> int:
    def no_start(settings: config.Settings) -> object:
        msg = "start_tts must not be called"
        raise AssertionError(msg)

    return web.serve(
        _settings(tmp_path),
        no_tts=no_tts,
        run_server=runner or _Runner(),
        open_url=(opened if opened is not None else []).append,
        start_tts=start_tts or no_start,
        check_ollama=check_ollama,
        chat_model=chat or FakeChatModel(),
        port_in_use=port_in_use,
    )


def test_serve_starts_app_and_opens_browser(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    runner = _Runner()
    opened: list[str] = []
    assert _serve(tmp_path, runner=runner, no_tts=True, opened=opened) == 0
    assert runner.args == ("127.0.0.1", PORT)
    assert opened == [f"http://127.0.0.1:{PORT}/"]
    assert f"http://127.0.0.1:{PORT}/" in capsys.readouterr().out
    assert (tmp_path / "data" / config.DATABASE_FILE).is_file()


def test_serve_no_browser_does_not_open(tmp_path: Path) -> None:
    opened: list[str] = []
    web.serve(
        _settings(tmp_path),
        open_browser=False,
        no_tts=True,
        run_server=_Runner(),
        open_url=opened.append,
        check_ollama=_ollama_up,
        chat_model=FakeChatModel(),
        port_in_use=lambda host, port: False,
    )
    assert opened == []


def test_serve_unopenable_database_raises_store_error(tmp_path: Path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("file", encoding="utf-8")
    settings = config.Settings(database_path=blocker / "sub" / "x.db", config_dir=tmp_path, data_dir=tmp_path)
    with pytest.raises(StoreError):
        web.serve(settings, run_server=_Runner(), open_url=lambda url: None, port_in_use=lambda host, port: False)


def test_serve_port_in_use_exits_without_touching_tts_or_ollama(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def ollama_must_not_run(settings: config.Settings) -> list[doctor.CheckResult]:
        msg = "check_ollama must not be called"
        raise AssertionError(msg)

    runner = _Runner()
    code = _serve(
        tmp_path,
        runner=runner,
        check_ollama=ollama_must_not_run,  # start_tts defaults to a stand-in that fails if it is called
        port_in_use=lambda host, port: (host, port) == ("127.0.0.1", PORT),
    )

    assert code == 1
    assert runner.app is None
    assert f"Fehlerheft is already running at http://127.0.0.1:{PORT}/" in capsys.readouterr().out
    assert not (tmp_path / "data" / config.DATABASE_FILE).exists()


def test_port_in_use_detects_a_listening_socket_and_a_free_port() -> None:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        assert web_app._port_in_use("127.0.0.1", port)
    assert not web_app._port_in_use("127.0.0.1", port)  # closed again: nothing listens


def test_serve_starts_tts_then_server_stops_tts_on_exit(tmp_path: Path) -> None:
    tts = _Tts(ours=True)
    runner = _Runner()
    stops_seen: list[int] = []

    def run(app: FastAPI, host: str, port: int, on_started: Callable[[], None]) -> None:
        stops_seen.append(tts.stops)
        runner(app, host, port, on_started)

    _serve(tmp_path, start_tts=lambda settings: tts, runner=run)
    assert stops_seen == [0]
    assert tts.stops == 1
    assert runner.app is not None
    assert runner.app.state.synthesizer is not None
    assert runner.app.state.transcriber is not None
    assert runner.app.state.notice is None


def test_serve_server_error_still_stops_tts(tmp_path: Path) -> None:
    tts = _Tts(ours=True)
    chat = FakeChatModel()

    def broken(app: FastAPI, host: str, port: int, on_started: Callable[[], None]) -> None:
        msg = "port in use"
        raise OSError(msg)

    with pytest.raises(OSError, match="port in use"):
        _serve(tmp_path, chat=chat, start_tts=lambda settings: tts, runner=broken)
    assert tts.stops == 1
    assert chat.unloaded == [config.Settings().live_model]


def test_serve_stops_tts_before_unloading_live_model(tmp_path: Path) -> None:
    events: list[str] = []
    live = config.Settings().live_model
    _serve(tmp_path, chat=_Recording(events), start_tts=lambda settings: _Tts(ours=True, events=events))
    assert events == ["tts.stop", f"unload:{live}"]


def test_serve_tts_stop_failure_does_not_mask_original_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    events: list[str] = []
    live = config.Settings().live_model
    tts = _Tts(ours=True, events=events, error=services.ServiceError("Piper would not stop"))

    def broken(app: FastAPI, host: str, port: int, on_started: Callable[[], None]) -> None:
        msg = "port in use"
        raise OSError(msg)

    with caplog.at_level(logging.WARNING, logger="fehlerheft.web.app"), pytest.raises(OSError, match="port in use"):
        _serve(tmp_path, chat=_Recording(events), start_tts=lambda settings: tts, runner=broken)
    assert events == ["tts.stop", f"unload:{live}"]  # the unload still ran after the failed stop
    assert "Piper would not stop" in capsys.readouterr().out
    assert "Piper would not stop" in caplog.text


def test_serve_tts_stop_failure_on_normal_exit_returns_zero(tmp_path: Path) -> None:
    tts = _Tts(ours=True, error=services.ServiceError("Piper would not stop"))
    assert _serve(tmp_path, start_tts=lambda settings: tts) == 0


def test_serve_reuses_running_tts_leaves_it_running(tmp_path: Path) -> None:
    tts = _Tts(ours=False)
    runner = _Runner()
    _serve(tmp_path, start_tts=lambda settings: tts, runner=runner)
    assert tts.stops == 0
    assert runner.app is not None
    assert runner.app.state.synthesizer is not None


def test_serve_tts_start_failure_runs_text_only(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def fail(settings: config.Settings) -> object:
        msg = "Piper is not installed"
        raise services.ServiceError(msg)

    runner = _Runner()
    assert _serve(tmp_path, start_tts=fail, runner=runner) == 0
    assert "Piper is not installed" in capsys.readouterr().out
    assert runner.app is not None
    assert runner.app.state.synthesizer is None
    page = TestClient(runner.app, base_url=LOCAL).get("/").text
    assert web_app.TEXT_ONLY_NOTICE in page


def test_serve_no_tts_skips_start(tmp_path: Path) -> None:
    runner = _Runner()
    _serve(tmp_path, no_tts=True, runner=runner)  # start_tts raises if called
    assert runner.app is not None
    assert runner.app.state.synthesizer is None
    assert web_app.TEXT_ONLY_NOTICE in TestClient(runner.app, base_url=LOCAL).get("/").text


def test_serve_ollama_down_prints_fix_continues(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def down(settings: config.Settings) -> list[doctor.CheckResult]:
        return [doctor.CheckResult("Ollama", doctor.Status.FAIL, "not reachable", "Start Ollama.")]

    runner = _Runner()
    assert _serve(tmp_path, no_tts=True, check_ollama=down, runner=runner) == 0
    out = capsys.readouterr().out
    assert "Start Ollama." in out
    assert "Carrying on; the partner cannot reply until it is fixed." in out
    assert runner.app is not None


def test_serve_unloads_live_model_on_exit(tmp_path: Path) -> None:
    chat = FakeChatModel()
    _serve(tmp_path, chat=chat, no_tts=True)
    assert chat.unloaded == [config.Settings().live_model]


def test_serve_unload_failure_is_only_logged(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    class Failing(FakeChatModel):
        def unload(self, model: str) -> None:
            msg = "gone"
            raise RuntimeError(msg)

    with caplog.at_level(logging.WARNING, logger="fehlerheft.web.app"):
        assert _serve(tmp_path, chat=Failing(), no_tts=True) == 0
    assert f"Could not unload {config.Settings().live_model}: gone" in caplog.text


def test_default_ollama_check_reports_unreachable_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        msg = "connection refused"
        raise httpx.ConnectError(msg, request=request)

    monkeypatch.setattr(doctor, "make_client", lambda: httpx.Client(transport=httpx.MockTransport(refuse)))
    settings = config.Settings(ollama_url="http://127.0.0.1:9", config_dir=tmp_path, data_dir=tmp_path)
    (result,) = web_app._check_ollama(settings)
    assert result.status is doctor.Status.FAIL
    assert "connection refused" in result.detail
    assert "Start Ollama" in result.fix


def test_run_uvicorn_calls_on_started_after_server_starts(monkeypatch: pytest.MonkeyPatch) -> None:
    started = threading.Event()
    calls: list[str] = []

    class FakeServer:
        def __init__(self, config: object) -> None:
            self.started = False

        def run(self) -> None:
            self.started = True
            assert started.wait(timeout=5)

    monkeypatch.setattr(web_app.uvicorn, "Server", FakeServer)
    web_app._run_uvicorn(FastAPI(), "127.0.0.1", PORT, lambda: (calls.append("started"), started.set()))
    assert calls == ["started"]


def test_run_uvicorn_failed_start_never_calls_on_started(monkeypatch: pytest.MonkeyPatch) -> None:
    class FailingServer:
        def __init__(self, config: object) -> None:
            self.started = False

        def run(self) -> None:
            msg = "port in use"
            raise OSError(msg)

    monkeypatch.setattr(web_app.uvicorn, "Server", FailingServer)
    calls: list[str] = []
    with pytest.raises(OSError, match="port in use"):
        web_app._run_uvicorn(FastAPI(), "127.0.0.1", PORT, lambda: calls.append("x"))
    assert calls == []


def test_main_serve_passes_no_browser(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen: list[tuple[bool, bool]] = []
    monkeypatch.setattr(config.platformdirs, "user_config_dir", lambda *a, **k: str(tmp_path))
    monkeypatch.setattr(
        web, "serve", lambda settings, *, open_browser, no_tts: seen.append((open_browser, no_tts)) or 0
    )
    assert cli.main(["serve", "--no-browser"]) == 0
    assert cli.main(["serve", "--no-tts"]) == 0
    assert seen == [(False, False), (True, True)]


def test_main_serve_database_error_exits_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(settings: config.Settings, *, open_browser: bool, no_tts: bool) -> int:
        raise StoreError(MESSAGE)

    monkeypatch.setattr(web, "serve", fail)
    assert cli.main(["serve"]) == 1
    assert "cannot open" in capsys.readouterr().err


def test_templates_use_no_remote_urls() -> None:
    templates = Path(web_app.__file__).parent / "templates"
    for path in templates.glob("*.html"):
        assert not re.search(r"https?://", path.read_text(encoding="utf-8")), path.name


# endregion
