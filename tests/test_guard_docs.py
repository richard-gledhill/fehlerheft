import io
import json
import os
import runpy
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
HOOK = ROOT / ".claude" / "hooks" / "guard_docs.py"


# region Test helpers
@dataclass
class HookResult:
    returncode: int
    stderr: str


HookRunner = Callable[[str | None], HookResult]
StdinRunner = Callable[[str], HookResult]


@pytest.fixture
def run_hook_stdin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> StdinRunner:
    """Run the hook script in-process the way Claude Code does: text on stdin, exit code and stderr out."""

    def _run(stdin: str) -> HookResult:
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
        monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
        code = 0
        try:
            runpy.run_path(str(HOOK), run_name="__main__")
        except SystemExit as exit_:
            code = exit_.code if isinstance(exit_.code, int) else 0
        return HookResult(returncode=code, stderr=capsys.readouterr().err)

    return _run


@pytest.fixture
def run_hook(tmp_path: Path, run_hook_stdin: StdinRunner) -> HookRunner:
    """Run the hook in-process with a Write payload for `file_path` (no `file_path` key when None)."""

    def _run(file_path: str | None) -> HookResult:
        tool_input = {} if file_path is None else {"file_path": file_path}
        payload = {"tool_name": "Write", "tool_input": tool_input, "cwd": str(tmp_path)}
        return run_hook_stdin(json.dumps(payload))

    return _run


def write_payload(root: Path, rel_path: str) -> str:
    """A Write tool call for `rel_path` under `root`, as Claude Code sends it on stdin."""
    payload = {"tool_name": "Write", "tool_input": {"file_path": str(root / rel_path)}, "cwd": str(root)}
    return json.dumps(payload)


def make_protected_files(root: Path) -> None:
    (root / "docs" / "development").mkdir(parents=True, exist_ok=True)
    for name in ("conventions.md", "constraints.md"):
        (root / "docs" / "development" / name).write_text("x", encoding="utf-8")


# endregion


@pytest.mark.parametrize(
    ("rel_path", "target"),
    [
        ("SPEC.md", "docs/development/plan/SPEC.md"),
        ("spec.md", "docs/development/plan/SPEC.md"),
        ("CONSTRAINTS.md", "docs/development/constraints.md"),
        ("Constraints.MD", "docs/development/constraints.md"),
        ("tasks/plan.md", "docs/development/plan/plan.md"),
        ("Tasks/Plan.md", "docs/development/plan/plan.md"),
        ("tasks/todo.md", "docs/development/plan/todo.md"),
        ("tasks/notes.md", "docs/development/plan/"),
        ("plan.md", "docs/development/plan/plan.md"),
        ("todo.md", "docs/development/plan/todo.md"),
        ("docs/development/SPEC.md", "docs/development/plan/SPEC.md"),
        ("docs/development/tasks/plan.md", "docs/development/plan/"),
    ],
)
def test_guard_misplaced_dev_docs_blocked_redirect(
    tmp_path: Path, rel_path: str, target: str, run_hook: HookRunner
) -> None:
    result = run_hook(str(tmp_path / rel_path))
    assert result.returncode == 2
    assert f"Write {target}" in result.stderr


@pytest.mark.parametrize("rel_path", ["docs/development/conventions.md", "docs/development/constraints.md"])
def test_guard_existing_protected_file_blocked(tmp_path: Path, rel_path: str, run_hook: HookRunner) -> None:
    make_protected_files(tmp_path)
    result = run_hook(str(tmp_path / rel_path))
    assert result.returncode == 2
    assert "protected" in result.stderr


def test_guard_protected_file_mixed_case_matches_filesystem(tmp_path: Path, run_hook: HookRunner) -> None:
    make_protected_files(tmp_path)
    mixed = tmp_path / "Docs" / "Development" / "Conventions.MD"
    # A differently-cased path is the same file only on a case-insensitive filesystem (Windows, macOS).
    expected = 2 if mixed.exists() else 0
    assert run_hook(str(mixed)).returncode == expected


@pytest.mark.parametrize("rel_path", ["docs/development/conventions.md", "docs/development/constraints.md"])
def test_guard_missing_protected_file_creation_passes(tmp_path: Path, rel_path: str, run_hook: HookRunner) -> None:
    assert run_hook(str(tmp_path / rel_path)).returncode == 0


@pytest.mark.parametrize(
    "rel_path",
    ["docs/development/requirements/auth-flow-prd.md", "docs/development/requirements/archive/old-prd.md"],
)
def test_guard_existing_requirements_file_edit_blocked(tmp_path: Path, rel_path: str, run_hook: HookRunner) -> None:
    # This project lists requirements/ in PROTECTED_DIRS, so existing requirements files are protected.
    existing = tmp_path / rel_path
    existing.parent.mkdir(parents=True)
    existing.write_text("Status: Draft", encoding="utf-8")
    result = run_hook(str(existing))
    assert result.returncode == 2
    assert "is protected" in result.stderr


@pytest.mark.parametrize(
    "rel_path",
    ["docs/development/requirements/auth-flow-prd.md", "docs/development/requirements/archive/old-prd.md"],
)
def test_guard_new_requirements_file_creation_passes(tmp_path: Path, rel_path: str, run_hook: HookRunner) -> None:
    (tmp_path / "docs" / "development" / "requirements").mkdir(parents=True)
    assert run_hook(str(tmp_path / rel_path)).returncode == 0


@pytest.mark.parametrize(
    "rel_path",
    [
        "docs/development/plan/SPEC.md",
        "docs/development/plan/plan.md",
        "docs/development/plan/todo.md",
        "docs/development/plan/archive/2026-10-auth-flow/SPEC.md",
        "docs/development/constraints.md",
        "docs/development/adr/ADR-001-x.md",
        "Docs/Development/Plan/SPEC.md",
        "docs/development/requirements/auth-flow-prd.md",
        "docs/development/requirements/PRD-template.md",
        "docs/development/rfcs/RFC-000-template.md",
        "docs/development/adr/ADR-000-template.md",
        "src/x.py",
        "docs/index.md",
        "docs/new-page.md",
        "mkdocs.yml",
    ],
)
def test_guard_allowed_paths_pass(tmp_path: Path, rel_path: str, run_hook: HookRunner) -> None:
    assert run_hook(str(tmp_path / rel_path)).returncode == 0


def test_guard_relative_path_resolved_against_root(run_hook: HookRunner) -> None:
    assert run_hook("SPEC.md").returncode == 2
    assert run_hook("docs/development/plan/SPEC.md").returncode == 0


def test_guard_path_outside_repo_passes(tmp_path: Path, run_hook: HookRunner) -> None:
    outside = tmp_path.parent / "SPEC.md"
    assert run_hook(str(outside)).returncode == 0


@pytest.mark.skipif(sys.platform != "win32", reason="Windows paths are case-insensitive")
@pytest.mark.parametrize(
    ("rel_path", "expected"),
    [
        ("SPEC.md", 2),
        ("tasks\\plan.md", 2),
        ("docs\\development\\plan\\SPEC.md", 0),
        ("DOCS\\Development\\Plan\\Spec.md", 0),
    ],
)
def test_guard_windows_mixed_case_paths_match(
    tmp_path: Path, rel_path: str, expected: int, run_hook: HookRunner
) -> None:
    mixed_root = str(tmp_path).swapcase()
    assert run_hook(f"{mixed_root}\\{rel_path}").returncode == expected


# region Malformed payload
@pytest.mark.parametrize(
    "stdin",
    [
        "",
        "not json",
        "[]",
        '{"tool_name": "Write"}',
        '{"tool_name": "Write", "tool_input": []}',
        '{"tool_name": "Write", "tool_input": {}}',
        '{"tool_name": "Write", "tool_input": {"file_path": ""}}',
        '{"tool_name": "Write", "tool_input": {"file_path": 3}}',
    ],
)
def test_guard_malformed_payload_blocked(stdin: str, run_hook_stdin: StdinRunner) -> None:
    # Fail closed: Claude Code lets a write through on any exit code but 2.
    result = run_hook_stdin(stdin)
    assert result.returncode == 2
    assert "can't check this write" in result.stderr


def test_guard_invalid_json_names_cause(run_hook_stdin: StdinRunner) -> None:
    assert "stdin is not valid JSON" in run_hook_stdin("not json").stderr


# endregion


# region Configured command
def _posix_shell() -> str | None:
    """The shell Claude Code runs hook commands in: `sh` on POSIX, Git Bash on Windows."""
    if sys.platform != "win32":
        return shutil.which("sh")
    configured = os.environ.get("CLAUDE_CODE_GIT_BASH_PATH")
    if configured and Path(configured).is_file():
        return configured
    # Not a bare `bash` lookup: on Windows that can be WSL's System32\bash.exe.
    git = shutil.which("git")
    if git:
        for parent in Path(git).resolve().parents:
            bash = parent / "bin" / "bash.exe"
            if bash.is_file():
                return str(bash)
    return None


def run_configured_command(project_dir: Path, stdin: str) -> subprocess.CompletedProcess[str]:
    """Run the hook command from .claude/settings.json in a POSIX shell, with `project_dir` as the project."""
    settings = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    (entry,) = settings["hooks"]["PreToolUse"]
    command = entry["hooks"][0]["command"]
    shell = _posix_shell()
    if shell is None:
        pytest.skip("no POSIX shell found (sh, or Git Bash on Windows) to run the hook command in")
    if shutil.which("uv") is None:
        pytest.skip("uv isn't on PATH, and the hook command runs the hook with uv")
    hooks_dir = project_dir / ".claude" / "hooks"
    hooks_dir.mkdir(parents=True)
    shutil.copy(HOOK, hooks_dir / HOOK.name)
    return subprocess.run(  # noqa: S603 - fixed shell and the repository's own hook command
        [shell, "-c", command],
        input=stdin,
        capture_output=True,
        text=True,
        cwd=project_dir,
        env={**os.environ, "CLAUDE_PROJECT_DIR": str(project_dir)},
        timeout=120,
        check=False,
    )


def test_configured_command_protected_file_blocked(tmp_path: Path) -> None:
    make_protected_files(tmp_path)
    result = run_configured_command(tmp_path, write_payload(tmp_path, "docs/development/conventions.md"))
    assert result.returncode == 2, result.stderr
    assert "protected" in result.stderr


def test_configured_command_allowed_path_passes(tmp_path: Path) -> None:
    result = run_configured_command(tmp_path, write_payload(tmp_path, "src/x.py"))
    assert result.returncode == 0, result.stderr


def test_configured_command_malformed_json_blocked(tmp_path: Path) -> None:
    result = run_configured_command(tmp_path, "not json")
    assert result.returncode == 2, result.stderr
    assert "stdin is not valid JSON" in result.stderr


# endregion
