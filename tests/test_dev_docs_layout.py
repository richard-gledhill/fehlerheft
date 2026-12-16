import json
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
DEV_DOCS = ROOT / "docs" / "development"
# Spelled in two parts so this file doesn't match its own no-reference check.
OLD_PLAN_DIR = "build" + "-plan"
SKIP_DIRS = {".git", ".venv", "site", ".idea", ".mypy_cache", ".pytest_cache", ".ruff_cache", "__pycache__"}
# Generated from past commit subjects, so it keeps the old name.
SKIP_FILES = {"CHANGELOG.md"}
SUBFOLDERS = ["requirements", "plan", "plan/archive", "rfcs", "adr", "architecture", "testing", "operations"]
TEMPLATES = ["requirements/PRD-template.md", "rfcs/RFC-000-template.md", "adr/ADR-000-template.md"]


def test_dev_docs_index_readme_exists() -> None:
    assert (DEV_DOCS / "README.md").is_file()


@pytest.mark.parametrize("folder", SUBFOLDERS)
def test_dev_docs_subfolder_readme_exists(folder: str) -> None:
    assert (DEV_DOCS / folder / "README.md").is_file()


@pytest.mark.parametrize("template", TEMPLATES)
def test_dev_docs_template_exists(template: str) -> None:
    assert (DEV_DOCS / template).is_file()


@pytest.mark.parametrize("template", TEMPLATES)
def test_dev_docs_template_has_no_jinja_markers(template: str) -> None:
    # A cookiecutter copy would render these markers instead of leaving the template unchanged.
    text = (DEV_DOCS / template).read_text(encoding="utf-8")
    assert "{{" not in text
    assert "{%" not in text


def test_dev_docs_plan_and_todo_require_spec() -> None:
    # The template shipped without plan.md/todo.md; in this project the agent workflows create them for the
    # current SPEC.md (AGENTS.md "Development docs location"), so they may exist only alongside it.
    plan_dir = DEV_DOCS / "plan"
    if (plan_dir / "plan.md").exists() or (plan_dir / "todo.md").exists():
        assert (plan_dir / "SPEC.md").is_file()
        assert (plan_dir / "plan.md").is_file()
        assert (plan_dir / "todo.md").is_file()


@pytest.mark.parametrize("old_path", ["SPEC.md", "tasks", OLD_PLAN_DIR])
def test_dev_docs_old_layout_absent(old_path: str) -> None:
    assert not (DEV_DOCS / old_path).exists()


def test_mkdocs_excludes_development_folder() -> None:
    text = (ROOT / "mkdocs.yml").read_text(encoding="utf-8")
    assert "exclude_docs: |\n  development/" in text.replace("\r\n", "\n")


def test_adr_dir_points_at_adr_folder() -> None:
    assert (ROOT / ".adr-dir").read_text(encoding="utf-8").strip() == "docs/development/adr"


def test_claude_md_imports_agents_and_conventions() -> None:
    lines = (ROOT / "CLAUDE.md").read_text(encoding="utf-8").split()
    assert lines == ["@AGENTS.md", "@docs/development/conventions.md"]


def test_conventions_md_exists() -> None:
    assert (DEV_DOCS / "conventions.md").is_file()


def test_constraints_md_exists() -> None:
    assert (DEV_DOCS / "constraints.md").is_file()


def test_agents_md_points_at_conventions_without_copying_them() -> None:
    text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "Read [`docs/development/conventions.md`](docs/development/conventions.md) before writing code." in text
    assert "reference `docs/development/conventions.md` instead of restating code style" in text
    assert "Don't change `conventions.md` or `constraints.md`" in text
    # The conventions live in one place; a summary copy in AGENTS.md would drift.
    assert "**Module layout**" not in text
    assert "**Module layout**" in (DEV_DOCS / "conventions.md").read_text(encoding="utf-8")


def test_contributing_links_to_conventions() -> None:
    assert "docs/development/conventions.md" in (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")


def test_agents_md_documents_dev_docs_paths() -> None:
    text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "## Development docs location" in text
    assert "`docs/development/plan/SPEC.md`" in text
    assert "`docs/development/plan/archive/<YYYY-MM-feature>/`" in text
    assert "live in `docs/development/requirements/`" in text
    assert "In local mode (the default), each RFC is a `docs/development/rfcs/RFC-NNN-title.md` file" in text
    assert "In tracker mode, the tracker is the single source of truth: don't create or copy RFCs into" in text
    assert "`docs/development/constraints.md`" in text
    assert "You may edit and add MkDocs pages" in text


def test_dev_docs_readme_has_ids_section_agents_md_cites() -> None:
    agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    readme = (DEV_DOCS / "README.md").read_text(encoding="utf-8")
    assert 'see "Abbreviations and IDs" in docs/development/README.md' in agents
    assert "## Abbreviations and IDs" in readme
    assert "### IDs" in readme


def test_hook_settings_register_guard_script() -> None:
    settings = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    (entry,) = settings["hooks"]["PreToolUse"]
    assert entry["matcher"] == "Write|Edit|MultiEdit"
    assert "guard_docs.py" in entry["hooks"][0]["command"]
    assert (ROOT / ".claude" / "hooks" / "guard_docs.py").is_file()


def test_agents_md_ties_repo_to_its_own_issue_tracking() -> None:
    text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "## Tracking work" in text
    assert "`issue`, `bugfix` or `rfc`" in text
    assert "including any cookiecutter-uv fork or template" in text
    assert "### When a GitHub Project is linked to the repository" in text
    assert "set its Status to `Backlog`" in text
    assert "**Backlog vs sprint.**" in text
    assert "Don't set `Done` by hand" in text


def test_readme_does_not_link_to_a_template_fork() -> None:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "fork" not in text.lower()


def test_repo_has_no_old_plan_dir_references() -> None:
    offenders = []
    for path in ROOT.rglob("*"):
        rel = path.relative_to(ROOT)
        if not path.is_file() or SKIP_DIRS.intersection(rel.parts) or rel.name in SKIP_FILES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue  # binary file
        if OLD_PLAN_DIR in text.lower():
            offenders.append(rel.as_posix())
    assert offenders == []
