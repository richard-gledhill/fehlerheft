"""Command-line entry point: ``fehlerheft <command>``.

Add a command by writing a ``_add_<name>`` function that registers its subparser and sets ``func``, then list it
in ``_COMMANDS``.
"""

from __future__ import annotations

import argparse
import logging
from collections.abc import Callable, Sequence
from pathlib import Path

from fehlerheft import doctor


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


_COMMANDS: list[Callable[[argparse._SubParsersAction[argparse.ArgumentParser]], None]] = [_add_doctor]
