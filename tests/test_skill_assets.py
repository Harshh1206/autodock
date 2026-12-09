from __future__ import annotations

from pathlib import Path

import pytest

from autodock.command import OPERATIONS

ROOT = Path(__file__).resolve().parent.parent


def _frontmatter(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n"), f"{path} must start with YAML frontmatter"
    block = text.split("---\n", 2)[1]
    fields = {}
    for line in block.splitlines():
        if ":" in line and not line.startswith(" "):
            key, value = line.split(":", 1)
            fields[key.strip()] = value.strip().strip('"')
    return fields


def test_root_skill_frontmatter_is_valid():
    skill = ROOT / "SKILL.md"
    assert skill.exists()
    fields = _frontmatter(skill)
    assert fields.get("name") == "autodock"
    assert fields.get("description")
    assert fields.get("license")


def test_opencode_skill_is_mirror_of_root():
    mirror = ROOT / ".opencode" / "skills" / "autodock" / "SKILL.md"
    assert mirror.exists()
    assert mirror.read_text(encoding="utf-8") == (ROOT / "SKILL.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "mirror",
    [
        ROOT / ".opencode" / "skills" / "autodock" / "SKILL.md",
        ROOT / ".claude" / "skills" / "autodock" / "SKILL.md",
        ROOT / ".agents" / "skills" / "autodock" / "SKILL.md",
    ],
)
def test_in_repo_skill_mirrors_match_canonical(mirror: Path):
    assert mirror.exists(), f"{mirror} missing; run scripts/install_agents.py to sync"
    assert mirror.read_text(encoding="utf-8") == (ROOT / "SKILL.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "command",
    [
        ROOT / ".opencode" / "commands" / "autodock.md",
        ROOT / "integrations" / "opencode" / "commands" / "autodock.md",
        ROOT / "integrations" / "claude-code" / "commands" / "autodock.md",
    ],
)
def test_command_uses_arguments_and_mentions_operations(command: Path):
    assert command.exists(), command
    text = command.read_text(encoding="utf-8")
    assert "$ARGUMENTS" in text
    assert "autodock" in text.lower()
    assert "do not print" in text.lower()
    for op in OPERATIONS:
        assert op in text, f"{command} does not mention operation '{op}'"


def test_opencode_command_matches_integration_template():
    project_command = ROOT / ".opencode" / "commands" / "autodock.md"
    template = ROOT / "integrations" / "opencode" / "commands" / "autodock.md"
    assert project_command.read_text(encoding="utf-8") == template.read_text(encoding="utf-8")


def test_opencode_uses_plural_commands_directory():
    assert (ROOT / ".opencode" / "commands" / "autodock.md").exists()
    legacy = ROOT / ".opencode" / "command"
    assert not legacy.exists()


def test_codex_agents_doc_mentions_skill_and_operations():
    doc = ROOT / "integrations" / "codex" / "AGENTS.md"
    text = doc.read_text(encoding="utf-8")
    assert "autodock" in text.lower()
    assert ".agents/skills" in text
    for op in ("scan", "plan", "generate", "deploy", "status", "stop", "report"):
        assert op in text


def test_references_bundle_present():
    refs = ROOT / "references"
    for name in ("architecture.md", "security.md", "testing.md", "troubleshooting.md"):
        assert (refs / name).exists()


def test_installation_script_present():
    script = ROOT / "scripts" / "install_agents.py"
    assert script.exists()
    text = script.read_text(encoding="utf-8")
    for agent in ("opencode", "claude", "codex"):
        assert agent in text
