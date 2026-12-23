"""``fehlerheft eval-live``: response time and GPU memory of candidate live models.

Serves NFR3 (response time: this measures speech-to-text plus the language model, a lower bound because the
text-to-speech time is added in Phase 2), NFR4 (Whisper plus the live model must fit in 16 GB of GPU memory) and
FR7.1 (the model is swappable, so several candidates are compared).

For each candidate model the command runs a few turns: transcribe one recording from a folder (cycling through
the files), send the transcript with a placeholder partner prompt to the model, and time both steps. The first
turn of a model includes loading it, so it is reported as *cold* and left out of the median and maximum. After the
turns, Ollama's ``GET /api/ps`` says how much memory it holds for the model (``size``, all of it, and
``size_vram``, the part on the GPU, so a partial offload shows) and ``GET /api/tags`` gives the model's size on
disk. Ollama's figures were seen far below reality (gemma4:12b: ``size`` and ``size_vram`` both 1.4 GB while
``nvidia-smi`` showed 11 GB in use and the file is 8 GB),
so a figure below the size on disk is flagged. ``nvidia-smi`` (if installed) says
how much the whole GPU uses, and the model is unloaded (``keep_alive: 0``) before the next one starts.
"""

from __future__ import annotations

import contextlib
import json
import logging
import shutil
import statistics
import subprocess
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import httpx

from fehlerheft.eval_stt import list_audio
from fehlerheft.models import (
    DEFAULT_OLLAMA_URL,
    ChatMessage,
    ChatModel,
    FasterWhisperTranscriber,
    ModelError,
    OllamaChatModel,
    Think,
    Transcriber,
)

_logger = logging.getLogger(__name__)

# region Constants and types

DEFAULT_TURNS = 5
GPU_BUDGET_MB = 16 * 1024
"""NFR4: Whisper and the live model together must fit in 16 GB of GPU memory."""

# Placeholder until Phase 1 provides the real partner prompts.
PLACEHOLDER_SYSTEM_PROMPT = (
    "Du bist ein freundlicher Gesprächspartner für Deutsch auf Niveau A2. "
    "Antworte kurz (höchstens zwei Sätze), mit einfachen Wörtern, und stelle am Ende eine einfache Frage."
)
_MB_PER_GB = 1024
_BYTES_PER_GB = 1024**3
_NVIDIA_SMI_TIMEOUT_S = 10.0
_PS_TIMEOUT_S = 10.0
"""Seconds to wait for ``/api/ps``; the chat calls use the adapter's own, longer timeout."""
_NOT_AVAILABLE = "not available"
_FULL_GPU_SHARE = 0.99
_LOW_SHARE_OF_DISK = 0.8


@dataclass(frozen=True)
class GpuMemory:
    """Memory of the first GPU, in MiB, as ``nvidia-smi`` reports it."""

    used_mb: float
    total_mb: float


GpuProbe = Callable[[], GpuMemory | None]


@dataclass(frozen=True)
class Turn:
    """One timed turn: speech-to-text, then the model."""

    audio: str
    transcript: str
    reply: str
    stt_ms: float
    llm_ms: float

    @property
    def total_ms(self) -> float:
        """Speech-to-text plus model time in milliseconds."""
        return self.stt_ms + self.llm_ms


@dataclass
class ModelResult:
    """The turns of one model and its memory use."""

    model: str
    cold: Turn | None = None
    warm: list[Turn] = field(default_factory=list)
    ollama_size_gb: float | None = None
    """``size`` from ``/api/ps``: the memory Ollama says the loaded model takes in total (GPU and CPU)."""
    ollama_vram_gb: float | None = None
    """``size_vram`` from ``/api/ps``: the part Ollama says is on the GPU."""
    disk_gb: float | None = None
    """The model's size on disk, from ``/api/tags``."""
    gpu: GpuMemory | None = None
    problems: list[str] = field(default_factory=list)

    @property
    def offloaded_share(self) -> float | None:
        """Share of the model on the GPU when Ollama says part of it is on the CPU; otherwise ``None``."""
        size, vram = self.ollama_size_gb, self.ollama_vram_gb
        if size is None or vram is None or vram >= size * _FULL_GPU_SHARE:
            return None
        return vram / size

    @property
    def fits_budget(self) -> bool | None:
        """Whether the GPU's memory in use (Whisper plus this model) is within 16 GB; ``None`` without data."""
        return None if self.gpu is None else self.gpu.used_mb <= GPU_BUDGET_MB


@dataclass
class Seams:
    """What a run depends on from outside; every field left ``None`` gets the real thing."""

    transcriber: Transcriber | None = None
    """Speech-to-text model; the faster-whisper adapter is created once if ``None``."""
    chat: ChatModel | None = None
    """Language model; the Ollama adapter if ``None``."""
    client: httpx.Client | None = None
    """HTTP client for ``/api/ps``; tests inject a mock transport."""
    gpu_probe: GpuProbe | None = None
    """Returns the GPU memory in use, or ``None``; :func:`probe_nvidia_smi` if ``None``."""
    clock: Callable[[], float] = time.perf_counter
    """Returns seconds; used to time the model."""


@dataclass
class Report:
    """Results per model and problems that are not about one model."""

    models: list[ModelResult] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


# endregion

# region Public API


def evaluate(
    folder: Path,
    models: Sequence[str],
    *,
    turns: int = DEFAULT_TURNS,
    ollama_url: str = DEFAULT_OLLAMA_URL,
    think: Think = False,
    seams: Seams | None = None,
) -> Report:
    """Time the turns of each model and measure its memory.

    Args:
        folder: Folder with the recordings (any audio files; no reference texts needed).
        models: Ollama model names to compare, in order.
        turns: Turns per model; the first is the cold one.
        ollama_url: Ollama base URL, used for ``/api/ps`` and by the default chat model.
        think: Thinking mode for the model: off, on, or a level such as ``"low"``.
        seams: Replacements for the speech-to-text model, chat model, HTTP client, GPU probe and clock.

    Returns:
        The report. A model that fails is reported with its problem and the run goes on with the next.
    """
    seams = seams or Seams()
    report = Report()
    audio = list_audio(folder)
    if not audio:
        report.problems.append(f"{folder}: no audio files found")
        return report
    if turns < 1:
        report.problems.append("--turns must be at least 1")
        return report
    transcriber = seams.transcriber or FasterWhisperTranscriber()
    probe = seams.gpu_probe or probe_nvidia_smi
    with contextlib.ExitStack() as stack:
        chat = seams.chat or stack.enter_context(OllamaChatModel(ollama_url))
        http = seams.client or stack.enter_context(httpx.Client(timeout=_PS_TIMEOUT_S))
        for model in models:
            result = ModelResult(model)
            report.models.append(result)
            try:
                _run_turns(result, audio, turns, transcriber, chat, seams.clock, think)
                result.gpu = probe()
                _read_ollama_memory(http, ollama_url, model, result)
            except ModelError as exc:
                result.problems.append(str(exc))
            finally:
                _unload(chat, model, result)
    return report


def probe_nvidia_smi() -> GpuMemory | None:
    """Read the first GPU's memory use from ``nvidia-smi``.

    Returns:
        The memory, or ``None`` if ``nvidia-smi`` is not on ``PATH``, fails, or prints something unexpected.
    """
    exe = shutil.which("nvidia-smi")
    if exe is None:
        return None
    try:
        # ``executable`` is the absolute path found by which(); argv[0] is only the display name. Every argument is
        # a literal and there is no shell.
        done = subprocess.run(
            ["./nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
            executable=exe,
            capture_output=True,
            text=True,
            timeout=_NVIDIA_SMI_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return parse_nvidia_smi(done.stdout) if done.returncode == 0 else None


def parse_nvidia_smi(output: str) -> GpuMemory | None:
    """Parse the CSV that ``nvidia-smi --query-gpu=memory.used,memory.total --format=csv,noheader,nounits`` prints.

    Args:
        output: The command's standard output; one line per GPU.

    Returns:
        The first GPU's memory, or ``None`` if the first line is not two numbers.
    """
    lines = output.strip().splitlines()
    parts = [p.strip() for p in lines[0].split(",")] if lines else []
    try:
        used, total = (float(p) for p in parts)
    except ValueError:
        return None
    return GpuMemory(used, total)


def format_report(report: Report, turns: int = DEFAULT_TURNS) -> str:
    """Render a report as plain text.

    Args:
        report: The report.
        turns: Turns that were requested per model, shown in the heading.

    Returns:
        The text to print.
    """
    lines = [
        f"eval-live: {turns} turns per model; the first (cold, includes model load) is left out of median and max.",
        "STT+LLM is a lower bound for NFR3: text-to-speech is added in Phase 2.",
    ]
    for r in report.models:
        lines += ["", f"Model {r.model}"]
        lines.extend(_format_model(r))
    if report.problems:
        lines += ["", "Problems:", *(f"  {p}" for p in report.problems)]
    return "\n".join(lines)


def to_json(report: Report) -> str:
    """Render a report as JSON with the same data as the text.

    Args:
        report: The report.

    Returns:
        A JSON document with ``models`` (turns and summaries) and ``problems``.
    """
    models: list[dict[str, Any]] = []
    for r in report.models:
        data = asdict(r)
        data["summary"] = {
            "stt_ms": _stats([t.stt_ms for t in r.warm]),
            "llm_ms": _stats([t.llm_ms for t in r.warm]),
            "stt_llm_ms": _stats([t.total_ms for t in r.warm]),
        }
        data["fits_16_gb"] = r.fits_budget
        models.append(data)
    return json.dumps({"models": models, "problems": report.problems}, ensure_ascii=False, indent=2)


# endregion

# region Helpers


def _run_turns(
    result: ModelResult,
    audio: list[Path],
    turns: int,
    transcriber: Transcriber,
    chat: ChatModel,
    clock: Callable[[], float],
    think: Think,
) -> None:
    for i in range(turns):
        path = audio[i % len(audio)]
        transcription = transcriber.transcribe(path)
        messages: list[ChatMessage] = [
            {"role": "system", "content": PLACEHOLDER_SYSTEM_PROMPT},
            {"role": "user", "content": transcription.text},
        ]
        start = clock()
        reply = chat.chat(messages, model=result.model, think=think)
        llm_ms = (clock() - start) * 1000
        turn = Turn(path.name, transcription.text, reply, transcription.elapsed_ms, llm_ms)
        if i == 0:
            result.cold = turn
        else:
            result.warm.append(turn)


def _read_ollama_memory(client: httpx.Client, base_url: str, model: str, result: ModelResult) -> None:
    root = base_url.rstrip("/")
    loaded = _find_entry(_get_models(client, f"{root}/api/ps", result.problems), model)
    if loaded is None:
        result.problems.append(f"GET /api/ps does not list {model}")
    else:
        result.ollama_size_gb = _gb(loaded.get("size"))
        result.ollama_vram_gb = _gb(loaded.get("size_vram"))
    pulled = _find_entry(_get_models(client, f"{root}/api/tags", result.problems), model)
    result.disk_gb = None if pulled is None else _gb(pulled.get("size"))


def _get_models(client: httpx.Client, url: str, problems: list[str]) -> list[dict[str, Any]]:
    try:
        response = client.get(url)
        response.raise_for_status()
        entries = response.json().get("models", [])
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        problems.append(f"GET {httpx.URL(url).path} failed: {exc}")
        return []
    return [entry for entry in entries if isinstance(entry, dict)]


def _find_entry(entries: list[dict[str, Any]], model: str) -> dict[str, Any] | None:
    wanted = _with_tag(model)
    for entry in entries:
        names = {entry.get("name"), entry.get("model")}
        if wanted in {_with_tag(n) for n in names if isinstance(n, str)}:
            return entry
    return None


def _with_tag(name: str) -> str:
    return name if ":" in name else f"{name}:latest"


def _gb(size: object) -> float | None:
    return size / _BYTES_PER_GB if isinstance(size, int | float) and not isinstance(size, bool) else None


def _unload(chat: ChatModel, model: str, result: ModelResult) -> None:
    try:
        chat.unload(model)
    except ModelError as exc:
        result.problems.append(f"could not unload {model}: {exc}")


def _stats(values: list[float]) -> dict[str, float] | None:
    return {"median": statistics.median(values), "max": max(values)} if values else None


def _format_ollama_memory(r: ModelResult) -> list[str]:
    def gb(value: float | None) -> str:
        return f"{value:.1f} GB" if value is not None else _NOT_AVAILABLE

    lines = [
        f"  Ollama memory for the model: total {gb(r.ollama_size_gb)}, on GPU (size_vram) {gb(r.ollama_vram_gb)}; "
        f"size on disk {gb(r.disk_gb)}"
    ]
    size = r.ollama_size_gb
    if (share := r.offloaded_share) is not None:
        lines.append(f"  partly on the CPU: {share * 100:.0f}% of the model is on the GPU")
    if size is not None and r.disk_gb is not None and size < r.disk_gb * _LOW_SHARE_OF_DISK:
        lines.append(
            "  Ollama's figure is below the model's size on disk and probably too low: trust the nvidia-smi line"
        )
    return lines


def _format_model(r: ModelResult) -> list[str]:
    lines: list[str] = []
    if r.cold is not None:
        lines.append(
            f"  cold turn (excluded): STT {r.cold.stt_ms:.0f} ms, LLM {r.cold.llm_ms:.0f} ms, "
            f"total {r.cold.total_ms:.0f} ms"
        )
    if r.warm:
        lines.append(f"  {'':<8} {'median ms':>10} {'max ms':>10}   (over {len(r.warm)} warm turns)")
        for label, values in (
            ("STT", [t.stt_ms for t in r.warm]),
            ("LLM", [t.llm_ms for t in r.warm]),
            ("STT+LLM", [t.total_ms for t in r.warm]),
        ):
            lines.append(f"  {label:<8} {statistics.median(values):>10.0f} {max(values):>10.0f}")
    else:
        lines.append("  no warm turns: use --turns 2 or more for median and max")
    lines.extend(_format_ollama_memory(r))
    if r.gpu is None:
        lines.append(f"  GPU memory in use (nvidia-smi): {_NOT_AVAILABLE}")
        lines.append("  Whisper + model fit in 16 GB (NFR4): cannot tell without nvidia-smi")
    else:
        lines.append(
            f"  GPU memory in use (nvidia-smi): {r.gpu.used_mb / _MB_PER_GB:.1f} GB "
            f"of {r.gpu.total_mb / _MB_PER_GB:.1f} GB"
        )
        verdict = "yes" if r.fits_budget else "NO"
        lines.append(f"  Whisper + model fit in 16 GB (NFR4): {verdict}")
    lines.extend(f"  problem: {p}" for p in r.problems)
    return lines


# endregion
