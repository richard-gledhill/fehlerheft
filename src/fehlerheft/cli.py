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

from fehlerheft import doctor, eval_corrections, eval_live, eval_stt
from fehlerheft.models import Think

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
    return int(args.func(args))


def _think_value(text: str) -> Think:
    """Turn a ``--think`` choice into the ``think`` value: ``off`` is ``False``, ``on`` is ``True``, a level stays."""
    return {"off": False, "on": True}.get(text, text)


def _add_think(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--think",
        choices=_THINK_CHOICES,
        default="off",
        help="thinking mode: off, on, or a level (low, medium, high: gpt-oss) (default: %(default)s)",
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
    p.add_argument("--ollama-url", default=doctor.DEFAULT_OLLAMA_URL, help="Ollama base URL (default: %(default)s)")
    p.add_argument("--tts-url", default=doctor.DEFAULT_TTS_URL, help="TTS server base URL (default: %(default)s)")
    p.add_argument("--model", action="append", default=[], help="Ollama model that must be pulled (repeatable)")
    p.add_argument("--voice-file", type=Path, default=None, help="Piper voice file (.onnx) to look for")
    p.set_defaults(func=_run_doctor)


def _run_doctor(args: argparse.Namespace) -> int:
    with doctor.make_client() as client:
        results = doctor.run_checks(client, args.ollama_url, args.tts_url, args.model, args.voice_file)
    print(doctor.format_report(results))
    return 1 if doctor.has_failure(results) else 0


def _add_eval_stt(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = sub.add_parser("eval-stt", help="measure how many deliberate mistakes survive transcription")
    p.add_argument("folder", type=Path, help="folder of NN.<audio> and NN.txt pairs")
    p.add_argument("--json", type=Path, default=None, metavar="PATH", help="also write the results as JSON")
    p.set_defaults(func=_run_eval_stt)


def _run_eval_stt(args: argparse.Namespace) -> int:
    report = eval_stt.evaluate(args.folder)
    print(eval_stt.format_report(report))
    if args.json is not None:
        args.json.write_text(eval_stt.to_json(report), encoding="utf-8")
    return 0 if report.files else 1


def _add_eval_live(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = sub.add_parser("eval-live", help="time speech-to-text plus model per candidate and measure GPU memory")
    p.add_argument("folder", type=Path, help="folder of recordings (any audio files)")
    p.add_argument("--model", action="append", required=True, help="Ollama model to test (repeatable)")
    p.add_argument("--turns", type=int, default=eval_live.DEFAULT_TURNS, help="turns per model (default: %(default)s)")
    p.add_argument("--ollama-url", default=doctor.DEFAULT_OLLAMA_URL, help="Ollama base URL (default: %(default)s)")
    _add_think(p)
    p.add_argument("--json", type=Path, default=None, metavar="PATH", help="also write the results as JSON")
    p.set_defaults(func=_run_eval_live)


def _run_eval_live(args: argparse.Namespace) -> int:
    report = eval_live.evaluate(
        args.folder, args.model, turns=args.turns, ollama_url=args.ollama_url, think=_think_value(args.think)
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
        help="evaluation set, resolved from the current directory (default: %(default)s)",
    )
    p.add_argument("--model", action="append", required=True, help="Ollama model to test (repeatable)")
    p.add_argument("--ollama-url", default=doctor.DEFAULT_OLLAMA_URL, help="Ollama base URL (default: %(default)s)")
    p.add_argument(
        "--threshold",
        type=float,
        default=eval_corrections.DEFAULT_CONFIDENCE_THRESHOLD,
        help="minimum confidence to keep a suggestion (default: %(default)s)",
    )
    _add_think(p)
    p.add_argument("--out", type=Path, default=None, metavar="PATH", help="also write a Markdown report")
    p.add_argument("--json", type=Path, default=None, metavar="PATH", help="also write the results as JSON")
    p.set_defaults(func=_run_eval_corrections)


def _run_eval_corrections(args: argparse.Namespace) -> int:
    try:
        data = eval_corrections.load_eval_sentences(args.data)
    except eval_corrections.EvalDataError as exc:
        print(f"{exc} Run from the repository root or pass --data PATH.", file=sys.stderr)
        return 2
    report = eval_corrections.evaluate(
        data, args.model, threshold=args.threshold, ollama_url=args.ollama_url, think=_think_value(args.think)
    )
    print(eval_corrections.format_report(report))
    if args.out is not None:
        args.out.write_text(eval_corrections.format_markdown(report, data), encoding="utf-8")
    if args.json is not None:
        args.json.write_text(eval_corrections.to_json(report), encoding="utf-8")
    return 0 if report.has_results else 1


_COMMANDS: list[Callable[[argparse._SubParsersAction[argparse.ArgumentParser]], None]] = [
    _add_doctor,
    _add_eval_stt,
    _add_eval_live,
    _add_eval_corrections,
]
