"""The web app factory, its request guards and the ``serve`` entry point (FR9, NFR1, NFR2).

Every collaborator (settings, store, chat model) is injected into :func:`create_app`, so tests build the app with
fakes. The Home routes live in ``web.home``, the session routes in ``web.sessions``, deleting a session in
``web.deletion``, the Patterns routes in ``web.patterns`` and the Settings page in ``web.settings_page``; this module
owns what they all share: templates, static files, the Host and Origin checks, and the error pages.
"""

from __future__ import annotations

import contextlib
import logging
import mimetypes
import socket
import threading
import webbrowser
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from functools import cache, partial
from pathlib import Path
from typing import Any

import httpx
import jinja2
import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException

from fehlerheft import audio, config, doctor, services
from fehlerheft.models import (
    ChatModel,
    FasterWhisperTranscriber,
    HttpSynthesizer,
    OllamaChatModel,
    Synthesizer,
    Transcriber,
)
from fehlerheft.store import ConflictError, NotFoundError, Store
from fehlerheft.web import deletion, home, media, patterns, reviews, sessions, settings_page
from fehlerheft.web.common import Refusal
from fehlerheft.web.in_flight import InFlight

__all__ = ["create_app", "serve"]

# region Constants and types

_logger = logging.getLogger(__name__)

_WEB_DIR = Path(__file__).parent
_LOCAL_HOSTS = ("127.0.0.1", "localhost")
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_STARTUP_POLL_S = 0.05
_PORT_CHECK_TIMEOUT_S = 1.0
_STATUS_TIMEOUT_S = 3.0

StartTts = Callable[[config.Settings], services.TtsServer]
"""Makes sure a Piper server answers and returns its handle (``services.start_tts``)."""

OllamaCheck = Callable[[config.Settings], list[doctor.CheckResult]]
"""Checks that Ollama answers and the models are pulled."""

PortInUse = Callable[[str, int], bool]
"""Whether something already accepts connections on ``host:port``."""

TEXT_ONLY_NOTICE = "Voice is off: replies are shown as text only."

RunServer = Callable[[FastAPI, str, int, Callable[[], None]], None]
"""Runs the app on ``host:port`` until stopped and calls the last argument once it accepts connections."""

# endregion

# region Public API


def create_app(
    settings: config.Settings,
    store: Store,
    chat_model: ChatModel,
    review_runner: reviews.ReviewRunner = reviews.thread_runner,
    transcriber: Transcriber | None = None,
    audio_dirs: audio.AudioDirs | None = None,
    synthesizer: Synthesizer | None = None,
    notice: str | None = None,
) -> FastAPI:
    """Build the web app.

    Interrupted reviews (sessions left ``reviewing`` by a stopped server) are moved to ``review_failed`` here, so every
    start of the app does it. Audio left behind by sessions past the review start is cleaned up the same way.

    Args:
        settings: The effective settings; the port decides which ``Host`` and ``Origin`` values are accepted.
        store: The learner's database.
        chat_model: The language model adapter used for the partner and the review.
        review_runner: Runs the review job; a background thread by default, tests pass a synchronous runner.
        transcriber: The speech-to-text model for voice turns; without one, a voice turn is refused with a message.
        audio_dirs: The audio folders; built from the settings by default.
        synthesizer: The text-to-speech model for the partner's lines; without one, replies are text only.
        notice: A banner shown on every page (for example that voice is off); none by default.

    Returns:
        The FastAPI app, with ``settings``, ``store``, ``chat_model``, ``review_runner``, ``transcriber``, ``synthesizer``, ``notice``, ``handover``, ``in_flight``, ``audio_dirs``, ``clock``, ``timezone``, ``piper_version``, ``status_client`` and ``templates`` on ``app.state``.
    """
    store.fail_interrupted_reviews()
    dirs = audio_dirs or audio.AudioDirs(settings.audio_work_dir, settings.audio_keep_dir)
    audio.clean_orphans(dirs, store, store.get_profile().keep_audio)
    app = FastAPI(title="Fehlerheft", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.state.store = store
    app.state.chat_model = chat_model
    app.state.review_runner = review_runner
    app.state.transcriber = transcriber
    app.state.synthesizer = synthesizer
    app.state.notice = notice
    app.state.clock = partial(datetime.now, UTC)  # the current time, for the greeting and the focus patterns
    app.state.timezone = None  # the zone times are shown in; None is the computer's own
    app.state.piper_version = cache(partial(services.installed_piper_version, settings))  # for Home's voice hint
    app.state.status_client = partial(httpx.Client, timeout=_STATUS_TIMEOUT_S)  # for the Settings page
    app.state.handover = services.Handover(transcriber, chat_model, settings)
    app.state.audio_dirs = dirs
    app.state.review_lock = threading.Lock()
    app.state.in_flight = InFlight()
    environment = jinja2.Environment(
        loader=jinja2.FileSystemLoader(_WEB_DIR / "templates"), autoescape=jinja2.select_autoescape(["html"])
    )
    app.state.templates = Jinja2Templates(env=environment)
    mimetypes.add_type("font/woff2", ".woff2")  # not every Windows registry or Python 3.12 knows it
    app.mount("/static", StaticFiles(directory=_WEB_DIR / "static"), name="static")

    allowed_hosts = {f"{name}:{settings.port}" for name in _LOCAL_HOSTS}
    allowed_origins = {f"http://{host}" for host in allowed_hosts}

    @app.middleware("http")
    async def guard(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        if (refusal := _refusal(request, allowed_hosts, allowed_origins)) is not None:
            return _error_page(request, *refusal)
        return await call_next(request)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: Exception) -> Response:
        status = exc.status_code if isinstance(exc, HTTPException) else 500
        if isinstance(exc, Refusal):
            return _error_page(request, status, str(exc.detail))
        return _error_page(request, status, _STATUS_MESSAGES.get(status, "Something went wrong."))

    @app.exception_handler(NotFoundError)
    async def not_found(request: Request, exc: Exception) -> Response:
        return _error_page(request, 404, _STATUS_MESSAGES[404])

    @app.exception_handler(ConflictError)
    async def conflict(request: Request, exc: Exception) -> Response:
        return _error_page(request, 409, str(exc) or _STATUS_MESSAGES[409])

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: Exception) -> Response:
        return _error_page(request, 422, "That request was not understood.")

    @app.exception_handler(Exception)
    async def server_error(request: Request, exc: Exception) -> Response:
        _logger.error("Unhandled error on %s %s", request.method, request.url.path, exc_info=exc)
        return _error_page(request, 500, "Something went wrong inside Fehlerheft.")

    app.include_router(home.router)
    app.include_router(sessions.router)
    app.include_router(reviews.router)
    app.include_router(patterns.router)
    app.include_router(media.router)
    app.include_router(deletion.router)
    app.include_router(settings_page.router)

    return app


def serve(
    settings: config.Settings,
    *,
    open_browser: bool = True,
    no_tts: bool = False,
    run_server: RunServer | None = None,
    open_url: Callable[[str], object] = webbrowser.open,
    start_tts: StartTts = services.start_tts,
    check_ollama: OllamaCheck | None = None,
    chat_model: ChatModel | None = None,
    port_in_use: PortInUse | None = None,
) -> int:
    """Start everything the app needs, run the web app until stopped, then stop what was started.

    If something already answers on the web port (usually another ``serve``), nothing is started or stopped: a second
    run must not touch the first one's Piper server. Ollama is only checked (it runs as its own app). Piper is reused if it already answers, else started here; if it
    cannot start, the app runs with text-only replies and a banner. On exit (a normal stop, Ctrl+C or an error) a
    Piper process started here is stopped and the live model is unloaded.

    Args:
        settings: The effective settings.
        open_browser: Open the start page in the default browser once the server accepts connections.
        no_tts: Do not start or use a TTS server; replies are text only.
        run_server: Starts the server; defaults to Uvicorn. Tests inject a stand-in.
        open_url: Opens a URL in the browser; tests inject a recorder.
        start_tts: Starts or finds the Piper server; tests inject a stand-in.
        check_ollama: Checks Ollama; defaults to the ``doctor`` check. Tests inject a stand-in.
        chat_model: The language model adapter; defaults to an ``OllamaChatModel`` at ``ollama_url``.
        port_in_use: Tells whether the web port is taken; defaults to a connection attempt. Tests inject a stand-in.

    Returns:
        The process exit code: 0 after a normal stop, 1 if the web port is already in use.

    Raises:
        StoreError: If the database cannot be opened.
    """
    url = f"http://{settings.host}:{settings.port}/"
    # Narrow race: a second ``serve`` started while Piper starts passes this check before uvicorn binds the port.
    if (port_in_use or _port_in_use)(settings.host, settings.port):
        print(f"Fehlerheft is already running at {url} (or another program uses port {settings.port}). Not starting.")
        return 1
    store = Store(settings.database_path or settings.data_dir / config.DATABASE_FILE)
    _report_ollama((check_ollama or _check_ollama)(settings))
    tts: services.TtsServer | None = None
    notice: str | None = None
    if no_tts:
        notice = TEXT_ONLY_NOTICE
    else:
        try:
            tts = start_tts(settings)
        except services.ServiceError as error:
            print(f"The TTS server did not start: {error}\nRun `fehlerheft doctor` for the fix. Replies are text only.")
            notice = TEXT_ONLY_NOTICE
    try:
        with contextlib.ExitStack() as stack:
            model = chat_model or stack.enter_context(OllamaChatModel(settings.ollama_url))
            try:
                _run(settings, store, model, tts is not None, notice, run_server, url, open_browser, open_url)
            finally:
                # Piper first, then the live model (plan step 6); neither may hide how the run ended.
                _stop_tts(tts)
                tts = None
                _unload_live_model(model, settings.live_model)
    finally:
        _stop_tts(tts)  # only reached with a Piper still running if the model adapter could not be created
    return 0


# endregion

# region Helpers

_STATUS_MESSAGES = {
    400: "That request was not understood.",
    403: "That is not allowed.",
    404: "That page does not exist.",
    405: "That action is not available here.",
    409: "That cannot be done right now.",
    411: "That upload did not say how large it is, so it was refused.",
    413: "That upload is too large.",
    415: "That file is not a supported audio type.",
}


def _refusal(request: Request, allowed_hosts: set[str], allowed_origins: set[str]) -> tuple[int, str] | None:
    # Any web page the learner visits can send requests to localhost: refuse a foreign Host (DNS rebinding)
    # and a foreign or "null" Origin on state-changing methods (CSRF).
    if request.headers.get("host", "").lower() not in allowed_hosts:
        _logger.warning("Rejected request with Host %r", request.headers.get("host"))
        return 400, "This address is not allowed. Open Fehlerheft at http://127.0.0.1."
    origin = request.headers.get("origin")
    if request.method not in _SAFE_METHODS and origin is not None and origin.lower() not in allowed_origins:
        _logger.warning("Rejected %s request with Origin %r", request.method, origin)
        return 403, "This request came from another site and was refused."
    # Starlette spools a whole multipart body to disk before the route runs, so its size is checked first.
    if request.headers.get("content-type", "").lower().startswith("multipart/form-data"):
        return _multipart_refusal(request)
    return None


def _multipart_refusal(request: Request) -> tuple[int, str] | None:
    length = request.headers.get("content-length")
    if length is None:
        _logger.warning("Rejected multipart %s %s without Content-Length", request.method, request.url.path)
        return 411, _STATUS_MESSAGES[411]
    if not length.isdigit():
        return 400, _STATUS_MESSAGES[400]
    if int(length) > audio.MAX_UPLOAD_BYTES:
        _logger.warning("Rejected multipart %s %s of %s bytes", request.method, request.url.path, length)
        return 413, _STATUS_MESSAGES[413]
    return None


def _templates(request: Request) -> Jinja2Templates:
    templates: Jinja2Templates = request.app.state.templates
    return templates


def _error_page(request: Request, status_code: int, message: str) -> Response:
    if request.headers.get("hx-request") == "true":
        # HTMX: show the message in the page's flash slot instead of swapping a whole page into the conversation.
        headers = {"X-Fragment": "1", "HX-Retarget": "#flash", "HX-Reswap": "innerHTML", "HX-Reselect": "unset"}
        return _templates(request).TemplateResponse(
            request, "_flash.html", {"message": message}, status_code=status_code, headers=headers
        )
    context: dict[str, Any] = {"status_code": status_code, "message": message}
    return _templates(request).TemplateResponse(request, "error.html", context, status_code=status_code)


def _run(
    settings: config.Settings,
    store: Store,
    chat_model: ChatModel,
    voice: bool,
    notice: str | None,
    run_server: RunServer | None,
    url: str,
    open_browser: bool,
    open_url: Callable[[str], object],
) -> None:
    synthesizer = HttpSynthesizer(settings.tts_url, settings.tts_voice) if voice else None
    try:
        app = create_app(
            settings,
            store,
            chat_model,
            transcriber=FasterWhisperTranscriber.from_settings(settings),
            synthesizer=synthesizer,
            notice=notice,
        )
        (run_server or _run_uvicorn)(
            app, settings.host, settings.port, lambda: _on_started(url, open_browser, open_url)
        )
    finally:
        if synthesizer is not None:
            synthesizer.close()


def _port_in_use(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=_PORT_CHECK_TIMEOUT_S):
            return True
    except OSError:
        return False


def _check_ollama(settings: config.Settings) -> list[doctor.CheckResult]:
    with doctor.make_client() as client:
        return doctor.check_ollama(client, settings.ollama_url, [settings.live_model])


def _report_ollama(results: list[doctor.CheckResult]) -> None:
    for result in results:
        if result.status is doctor.Status.FAIL:
            print(
                f"{result.name}: {result.detail}. {result.fix}\nCarrying on; the partner cannot reply until it is fixed."
            )


def _stop_tts(tts: services.TtsServer | None) -> None:
    if tts is None:
        return
    try:
        tts.stop()
    except services.ServiceError as error:  # a failed stop must not mask the error that ended the run
        _logger.warning("Could not stop the TTS server: %s", error)
        print(f"The TTS server did not stop cleanly: {error}")


def _unload_live_model(chat_model: ChatModel, model: str) -> None:
    try:
        chat_model.unload(model)
    except Exception as error:  # housekeeping on the way out must not hide the real outcome
        _logger.warning("Could not unload %s: %s", model, error)


def _on_started(url: str, open_browser: bool, open_url: Callable[[str], object]) -> None:
    print(f"Fehlerheft is running at {url} (press Ctrl+C to stop).")
    if open_browser:
        open_url(url)


def _run_uvicorn(app: FastAPI, host: str, port: int, on_started: Callable[[], None]) -> None:
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="warning"))
    stop = threading.Event()

    def announce() -> None:
        while not server.started and not stop.wait(_STARTUP_POLL_S):
            pass
        if server.started:
            on_started()

    watcher = threading.Thread(target=announce, daemon=True)
    watcher.start()
    try:
        server.run()
    finally:
        stop.set()
        watcher.join()


# endregion
