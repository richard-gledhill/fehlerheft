"""Command-line entry point: ``fehlerheft <command>``.

Add a command by writing a ``_add_<name>`` function that registers its subparser and sets ``func``, then list it
in ``_COMMANDS``.
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TextIO

from fehlerheft import benchmark, config, doctor, eval_corrections, eval_live, eval_stt, services, store, web
from fehlerheft.models import FasterWhisperTranscriber, Think

_THINK_CHOICES = ("off", "on", "low", "medium", "high")


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line.

    Args:
        argv: Arguments without the program name; defaults to ``sys.argv[1:]``.

    Returns:
        The process exit code: 0 on success, non-zero on failure.
    """
    parser = _build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    try:
        return int(args.func(args))
    except config.ConfigError as exc:
        print(exc, file=sys.stderr)
        return 2


def _local_url(text: str) -> str:
    """Check an ``--ollama-url`` value for argparse: the host must be this computer (NFR1)."""
    try:
        return config.check_local_url(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _think_value(text: str | None, default: Think) -> Think:
    """Turn a ``--think`` choice into the ``think`` value: ``off`` is ``False``, ``on`` is ``True``, a level stays."""
    if text is None:
        return default
    return {"off": False, "on": True}.get(text, text)


def _settings() -> config.Settings:
    """Load the settings; a bad config file or variable is reported by :func:`main`."""
    return config.load_settings()


def _add_think(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--think",
        choices=_THINK_CHOICES,
        default=None,
        help="thinking mode: off, on, or a level (low, medium, high: gpt-oss) (default: from config, normally off)",
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="fehlerheft", description="Fehlerheft, a German speaking tutor.")
    sub = parser.add_subparsers(dest="command", required=True, metavar="command")
    for add in _COMMANDS:
        add(sub)
    return parser


# ``_SubParsersAction`` is private in argparse; it is the only name for the object ``add_subparsers`` returns,
# so annotations use it (mypy needs the annotation, nothing is called on it beyond the public ``add_parser``).
def _add_doctor(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = sub.add_parser("doctor", help="check the local setup and print fixes")
    p.add_argument(
        "--ollama-url", default=None, type=_local_url, help="Ollama base URL on this computer (default: from config)"
    )
    p.add_argument("--tts-url", default=None, help="TTS server base URL (default: from config)")
    p.add_argument(
        "--model",
        action="append",
        default=[],
        help="Ollama model that must be pulled (repeatable; default: the configured live and review models)",
    )
    p.add_argument(
        "--voice-file", type=Path, default=None, help="Piper voice file (.onnx) to look for (default: from config)"
    )
    p.set_defaults(func=_run_doctor)


def _run_doctor(args: argparse.Namespace) -> int:
    settings = _settings()
    models = args.model or list(dict.fromkeys([settings.live_model, settings.review_model]))
    with doctor.make_client() as client:
        results = doctor.run_checks(
            client,
            args.ollama_url or settings.ollama_url,
            args.tts_url or settings.tts_url,
            models,
            args.voice_file or doctor.default_voice_file(settings),
            lambda: services.tts_command(settings, services.uv_tool_dir()),
            settings,
            benchmark.recordings_dir(settings),
        )
    print(doctor.format_report(results))
    return 1 if doctor.has_failure(results) else 0


def _add_eval_stt(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = sub.add_parser("eval-stt", help="measure how many deliberate mistakes survive transcription")
    p.add_argument("folder", type=Path, help="folder of NN.<audio> and NN.txt pairs")
    p.add_argument("--json", type=Path, default=None, metavar="PATH", help="also write the results as JSON")
    p.set_defaults(func=_run_eval_stt)


def _run_eval_stt(args: argparse.Namespace) -> int:
    transcriber = FasterWhisperTranscriber.from_settings(_settings())
    report = eval_stt.evaluate(args.folder, transcriber)
    print(eval_stt.format_report(report))
    if args.json is not None:
        args.json.write_text(eval_stt.to_json(report), encoding="utf-8")
    return 0 if report.files else 1


def _add_eval_live(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = sub.add_parser("eval-live", help="time speech-to-text plus model per candidate and measure GPU memory")
    p.add_argument("folder", type=Path, help="folder of recordings (any audio files)")
    p.add_argument(
        "--model", action="append", default=[], help="Ollama model to test (repeatable; default: the live model)"
    )
    p.add_argument("--turns", type=int, default=eval_live.DEFAULT_TURNS, help="turns per model (default: %(default)s)")
    p.add_argument(
        "--ollama-url", default=None, type=_local_url, help="Ollama base URL on this computer (default: from config)"
    )
    _add_think(p)
    p.add_argument("--json", type=Path, default=None, metavar="PATH", help="also write the results as JSON")
    p.set_defaults(func=_run_eval_live)


def _run_eval_live(args: argparse.Namespace) -> int:
    settings = _settings()
    report = eval_live.evaluate(
        args.folder,
        args.model or [settings.live_model],
        turns=args.turns,
        ollama_url=args.ollama_url or settings.ollama_url,
        think=_think_value(args.think, settings.think),
        seams=eval_live.Seams(transcriber=FasterWhisperTranscriber.from_settings(settings)),
    )
    print(eval_live.format_report(report, args.turns))
    if args.json is not None:
        args.json.write_text(eval_live.to_json(report), encoding="utf-8")
    return 0 if report.models and not report.problems and all(m.cold for m in report.models) else 1


def _add_eval_corrections(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = sub.add_parser("eval-corrections", help="score review models on the German correction evaluation set")
    p.add_argument(
        "--data",
        type=Path,
        default=eval_corrections.DEFAULT_DATA_PATH,
        help="evaluation set (default: the one in the package)",
    )
    p.add_argument(
        "--model", action="append", default=[], help="Ollama model to test (repeatable; default: the review model)"
    )
    p.add_argument(
        "--ollama-url", default=None, type=_local_url, help="Ollama base URL on this computer (default: from config)"
    )
    p.add_argument(
        "--threshold",
        type=float,
        default=None,
        help="minimum confidence to keep a suggestion (default: from config, normally 0.7)",
    )
    _add_think(p)
    p.add_argument("--out", type=Path, default=None, metavar="PATH", help="also write a Markdown report")
    p.add_argument("--json", type=Path, default=None, metavar="PATH", help="also write the results as JSON")
    p.set_defaults(func=_run_eval_corrections)


def _run_eval_corrections(args: argparse.Namespace) -> int:
    try:
        data = eval_corrections.load_eval_sentences(args.data)
    except eval_corrections.EvalDataError as exc:
        print(f"{exc} Check the --data PATH.", file=sys.stderr)
        return 2
    settings = _settings()
    report = eval_corrections.evaluate(
        data,
        args.model or [settings.review_model],
        threshold=args.threshold if args.threshold is not None else settings.review_threshold,
        ollama_url=args.ollama_url or settings.ollama_url,
        think=_think_value(args.think, settings.think),
    )
    print(eval_corrections.format_report(report))
    if args.out is not None:
        args.out.write_text(eval_corrections.format_markdown(report, data), encoding="utf-8")
    if args.json is not None:
        args.json.write_text(eval_corrections.to_json(report), encoding="utf-8")
    return 0 if report.has_results else 1


def _add_benchmark(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = sub.add_parser("benchmark", help="compare local models with the default ones on the same inputs")
    p.add_argument(
        "--model",
        action="append",
        default=[],
        help="Ollama model to test (repeatable; default: the configured live and review models)",
    )
    p.add_argument(
        "--whisper-model",
        action="append",
        default=[],
        help="Whisper model to test (repeatable; default: from config)",
    )
    p.add_argument("--role", choices=benchmark.ROLES, default="both", help="which models (default: %(default)s)")
    p.add_argument(
        "--recordings",
        type=Path,
        default=None,
        metavar="FOLDER",
        help="your own NN.<audio> and NN.txt pairs (default: eval/recordings in the data folder, if any)",
    )
    p.add_argument(
        "--ollama-url", default=None, type=_local_url, help="Ollama base URL on this computer (default: from config)"
    )
    _add_think(p)
    p.set_defaults(func=_run_benchmark)


def _run_benchmark(args: argparse.Namespace) -> int:
    settings = _settings()
    options = benchmark.Options(args.model, args.whisper_model, args.role, args.recordings)
    try:
        report = benchmark.run(
            settings,
            options,
            ollama_url=args.ollama_url or settings.ollama_url,
            think=_think_value(args.think, settings.think),
        )
    except (benchmark.BenchmarkError, eval_corrections.EvalDataError) as exc:
        _print(str(exc), file=sys.stderr)
        return 2
    _print(benchmark.format_markdown(report, unmatched=False))
    try:
        markdown, data = benchmark.write_results(report, benchmark.results_dir(settings))
    except OSError as exc:
        _print(f"Could not write the results: {exc}", file=sys.stderr)
        return 1
    _print(f"Results written to {markdown} and {data.name}")
    return 0 if report.complete else 1


def _print(text: str, file: TextIO | None = None) -> None:
    """Print, replacing what the console's code page cannot show (a redirected Windows console may not do umlauts)."""
    stream = file or sys.stdout
    encoding = stream.encoding or "utf-8"
    print(text.encode(encoding, "replace").decode(encoding), file=stream)


def _add_config(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = sub.add_parser("config", help="show the effective settings, or write a config file to edit")
    p.add_argument("--init", action="store_true", help="write a commented config.toml (never overwrites)")
    p.add_argument(
        "--languages",
        action="store_true",
        help="with --init, also copy the category, scenario, voice and cue files for editing (they stop following updates)",
    )
    p.set_defaults(func=_run_config)


def _run_config(args: argparse.Namespace) -> int:
    settings = _settings()
    if args.languages and not args.init:
        print("--languages only works together with --init.", file=sys.stderr)
        return 2
    if args.init:
        written = config.init_config(settings, languages=args.languages)
        for path in written:
            print(f"Wrote {path}")
        if not written:
            print("Nothing written: the files already exist.")
        return 0
    print(f"Config file: {settings.config_file} ({'found' if settings.config_file.is_file() else 'not found'})")
    print(f"Language overrides: {settings.language_override_dir}")
    print(f"Data folder: {settings.data_dir}")
    for name, value in settings.model_dump(exclude={"config_dir", "data_dir"}).items():
        print(f"{name} = {value}")
    return 0


def _add_serve(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = sub.add_parser("serve", help="start the local web app and open it in the browser")
    p.add_argument("--no-browser", action="store_true", help="do not open the browser")
    p.add_argument("--no-tts", action="store_true", help="do not start or use the TTS server: replies are text only")
    p.set_defaults(func=_run_serve)


def _run_serve(args: argparse.Namespace) -> int:
    try:
        return web.serve(_settings(), open_browser=not args.no_browser, no_tts=args.no_tts)
    except store.StoreError as exc:
        print(exc, file=sys.stderr)
        return 1


_COMMANDS: list[Callable[[argparse._SubParsersAction[argparse.ArgumentParser]], None]] = [
    _add_doctor,
    _add_eval_stt,
    _add_eval_live,
    _add_eval_corrections,
    _add_benchmark,
    _add_config,
    _add_serve,
]
