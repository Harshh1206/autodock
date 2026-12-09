from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import install_agents as ia  # noqa: E402


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    return root


def test_agent_paths_project_and_user(tmp_path: Path):
    root = tmp_path / "p"
    root.mkdir()
    home = tmp_path / "home"
    op = ia.agent_paths("opencode", "project", root)
    assert op.skill_dir == root / ".opencode" / "skills" / "autodock"
    assert op.command_file == root / ".opencode" / "commands" / "autodock.md"
    cl = ia.agent_paths("claude", "user", root, home=home)
    assert cl.skill_dir == home / ".claude" / "skills" / "autodock"
    cx = ia.agent_paths("codex", "project", root)
    assert cx.command_file is None
    assert cx.skill_dir == root / ".agents" / "skills" / "autodock"


def test_supported_agents_parsing():
    assert ia.supported_agents("all") == ["opencode", "claude", "codex"]
    assert ia.supported_agents("opencode, claude") == ["opencode", "claude"]
    with pytest.raises(ValueError):
        ia.supported_agents("nope")


def test_install_all_project_creates_expected_files(project: Path):
    reports = [ia.install_agent(a, "project", project) for a in ia.AGENT_NAMES]
    assert all(r.ok for r in reports)
    assert (project / ".opencode" / "skills" / "autodock" / "SKILL.md").exists()
    assert (project / ".opencode" / "commands" / "autodock.md").exists()
    assert (project / ".claude" / "skills" / "autodock" / "SKILL.md").exists()
    assert (project / ".claude" / "commands" / "autodock.md").exists()
    assert (project / ".agents" / "skills" / "autodock" / "SKILL.md").exists()
    assert (project / ".agents" / "skills" / "autodock" / "references" / "architecture.md").exists()


def test_install_is_idempotent(project: Path):
    ia.install_agent("opencode", "project", project)
    report = ia.install_agent("opencode", "project", project)
    assert report.ok
    assert report.up_to_date
    assert not report.written


def test_install_does_not_overwrite_without_force(project: Path):
    ia.install_agent("opencode", "project", project)
    skill = project / ".opencode" / "skills" / "autodock" / "SKILL.md"
    skill.write_text("USER EDIT\n", encoding="utf-8")
    report = ia.install_agent("opencode", "project", project, force=False, assume_yes=False)
    assert report.skipped
    assert "USER EDIT" in skill.read_text(encoding="utf-8")


def test_install_force_overwrites(project: Path):
    ia.install_agent("opencode", "project", project)
    skill = project / ".opencode" / "skills" / "autodock" / "SKILL.md"
    skill.write_text("USER EDIT\n", encoding="utf-8")
    report = ia.install_agent("opencode", "project", project, force=True)
    assert report.ok
    assert "name: autodock" in skill.read_text(encoding="utf-8")


def test_upgrade_backs_up_existing(project: Path):
    ia.install_agent("opencode", "project", project)
    skill = project / ".opencode" / "skills" / "autodock" / "SKILL.md"
    skill.write_text("OLD\n", encoding="utf-8")
    report = ia.install_agent("opencode", "project", project, force=True, upgrade=True)
    assert report.ok
    backups = list(skill.parent.glob("SKILL.md.bak-*"))
    assert backups, "expected a backup file after --upgrade"


def test_dry_run_writes_nothing(project: Path):
    report = ia.install_agent("opencode", "project", project, dry_run=True)
    assert report.ok
    assert report.written
    assert not (project / ".opencode").exists()


def test_verify_detects_missing_arguments(project: Path):
    ia.install_agent("opencode", "project", project)
    command = project / ".opencode" / "commands" / "autodock.md"
    command.write_text("# autodock\nNo placeholder here.\n", encoding="utf-8")
    report = ia.verify_agent("opencode", "project", project)
    assert not report.ok
    assert any("$ARGUMENTS" in e for e in report.errors)


def test_verify_passes_after_install(project: Path):
    ia.install_agent("opencode", "project", project)
    assert ia.verify_agent("opencode", "project", project).ok


def test_uninstall_removes_installed_files(project: Path):
    ia.install_agent("opencode", "project", project)
    report = ia.uninstall_agent("opencode", "project", project)
    assert report.ok
    assert not (project / ".opencode" / "skills" / "autodock").exists()
    assert not (project / ".opencode" / "commands" / "autodock.md").exists()


def test_uninstall_keeps_foreign_command(project: Path):
    ia.install_agent("opencode", "project", project)
    command = project / ".opencode" / "commands" / "autodock.md"
    command.write_text("# something else entirely\n", encoding="utf-8")
    ia.uninstall_agent("opencode", "project", project)
    assert command.exists()


def test_user_scope_uses_home(project: Path, tmp_path: Path):
    home = tmp_path / "home"
    report = ia.install_agent("codex", "user", project, home=home)
    assert report.ok
    assert (home / ".agents" / "skills" / "autodock" / "SKILL.md").exists()
    assert not (project / ".agents").exists()


def test_main_dry_run_returns_zero(project: Path, capsys):
    assert ia.main(["--agents", "all", "--project", str(project), "--dry-run"]) == 0
    assert not (project / ".opencode").exists()


def test_main_invalid_agent_returns_two(project: Path):
    assert ia.main(["--agents", "nope", "--project", str(project)]) == 2


def test_main_missing_project_returns_two(tmp_path: Path):
    assert ia.main(["--project", str(tmp_path / "missing")]) == 2
