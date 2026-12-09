#!/usr/bin/env python3
"""Install AutoDOCK's skill and command into supported AI coding agents.

Supported agents:
    opencode   skill + /autodock command
    claude     skill + /autodock command
    codex      skill only (Codex has no native slash command)

Scopes:
    project    write under the target project (default)
    user       write under the current user's home directory

Examples:
    python scripts/install_agents.py --agents all --scope project
    python scripts/install_agents.py --agents opencode --scope user
    python scripts/install_agents.py --verify
    python scripts/install_agents.py --upgrade --force
    python scripts/install_agents.py --uninstall

Safety: an existing skill/command is never overwritten silently. Use --force
(or answer the interactive prompt) to replace it. --upgrade first backs up the
existing files.
"""

from __future__ import annotations

import argparse
import shutil
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
SKILL_SRC = ROOT / "SKILL.md"
REFERENCES_SRC = ROOT / "references"

AGENT_NAMES = ("opencode", "claude", "codex")

COMMAND_SOURCES = {
    "opencode": ROOT / "integrations" / "opencode" / "commands" / "autodock.md",
    "claude": ROOT / "integrations" / "claude-code" / "commands" / "autodock.md",
}


@dataclass
class AgentPaths:
    skill_dir: Path
    command_file: Optional[Path] = None
    references_dir: Optional[Path] = None


@dataclass
class InstallReport:
    agent: str
    scope: str
    written: List[str] = field(default_factory=list)
    up_to_date: List[str] = field(default_factory=list)
    skipped: List[str] = field(default_factory=list)
    removed: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def supported_agents(values: str) -> List[str]:
    if not values or values.strip().lower() == "all":
        return list(AGENT_NAMES)
    agents: List[str] = []
    for raw in values.split(","):
        name = raw.strip().lower()
        if not name:
            continue
        if name not in AGENT_NAMES:
            raise ValueError(f"Unknown agent '{name}'. Choose from: {', '.join(AGENT_NAMES)}, all")
        if name not in agents:
            agents.append(name)
    return agents or list(AGENT_NAMES)


def agent_paths(agent: str, scope: str, project_root: Path, home: Optional[Path] = None) -> AgentPaths:
    """Resolve install locations for an agent/scope."""
    home = home or Path.home()
    if scope == "project":
        base = project_root
        if agent == "opencode":
            return AgentPaths(
                skill_dir=base / ".opencode" / "skills" / "autodock",
                command_file=base / ".opencode" / "commands" / "autodock.md",
                references_dir=base / ".opencode" / "skills" / "autodock" / "references",
            )
        if agent == "claude":
            return AgentPaths(
                skill_dir=base / ".claude" / "skills" / "autodock",
                command_file=base / ".claude" / "commands" / "autodock.md",
                references_dir=base / ".claude" / "skills" / "autodock" / "references",
            )
        if agent == "codex":
            return AgentPaths(
                skill_dir=base / ".agents" / "skills" / "autodock",
                references_dir=base / ".agents" / "skills" / "autodock" / "references",
            )
    elif scope == "user":
        if agent == "opencode":
            return AgentPaths(
                skill_dir=home / ".config" / "opencode" / "skills" / "autodock",
                command_file=home / ".config" / "opencode" / "commands" / "autodock.md",
                references_dir=home / ".config" / "opencode" / "skills" / "autodock" / "references",
            )
        if agent == "claude":
            return AgentPaths(
                skill_dir=home / ".claude" / "skills" / "autodock",
                command_file=home / ".claude" / "commands" / "autodock.md",
                references_dir=home / ".claude" / "skills" / "autodock" / "references",
            )
        if agent == "codex":
            return AgentPaths(
                skill_dir=home / ".agents" / "skills" / "autodock",
                references_dir=home / ".agents" / "skills" / "autodock" / "references",
            )
    raise ValueError(f"Unsupported agent/scope: {agent}/{scope}")


def _confirm(question: str, assume_yes: bool) -> bool:
    if assume_yes:
        return True
    if not sys.stdin.isatty():
        return False
    try:
        return input(question + " [y/N]: ").strip().lower() in {"y", "yes"}
    except (EOFError, KeyboardInterrupt):
        return False


def _install_file(
    src: Path,
    dest: Path,
    report: InstallReport,
    *,
    force: bool,
    assume_yes: bool,
    dry_run: bool,
    backup: bool,
) -> None:
    if not src.exists():
        report.errors.append(f"source missing: {src}")
        return
    if dest.exists():
        try:
            same = dest.read_text(encoding="utf-8") == src.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            same = False
        if same:
            report.up_to_date.append(str(dest))
            return
        if not force and not _confirm(f"Overwrite existing {dest}?", assume_yes):
            report.skipped.append(str(dest))
            return
        if backup and not dry_run:
            stamp = time.strftime("%Y%m%d-%H%M%S")
            backup_path = dest.with_suffix(dest.suffix + f".bak-{stamp}")
            try:
                shutil.copy2(dest, backup_path)
            except OSError as exc:
                report.errors.append(f"backup failed for {dest}: {exc}")
                return
    if dry_run:
        report.written.append(str(dest))
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)
    report.written.append(str(dest))


def _install_references(
    src_dir: Path,
    dest_dir: Path,
    report: InstallReport,
    *,
    force: bool,
    assume_yes: bool,
    dry_run: bool,
    backup: bool,
) -> None:
    if not src_dir.exists():
        return
    for src in sorted(p for p in src_dir.rglob("*") if p.is_file()):
        rel = src.relative_to(src_dir)
        _install_file(
            src,
            dest_dir / rel,
            report,
            force=force,
            assume_yes=assume_yes,
            dry_run=dry_run,
            backup=backup,
        )


def install_agent(
    agent: str,
    scope: str,
    project_root: Path,
    *,
    home: Optional[Path] = None,
    force: bool = False,
    assume_yes: bool = False,
    dry_run: bool = False,
    upgrade: bool = False,
) -> InstallReport:
    report = InstallReport(agent=agent, scope=scope)
    if not SKILL_SRC.exists():
        report.errors.append(f"AutoDOCK SKILL.md not found at {SKILL_SRC}")
        return report
    paths = agent_paths(agent, scope, project_root, home=home)
    _install_file(
        SKILL_SRC,
        paths.skill_dir / "SKILL.md",
        report,
        force=force,
        assume_yes=assume_yes,
        dry_run=dry_run,
        backup=upgrade,
    )
    if paths.references_dir is not None:
        _install_references(
            REFERENCES_SRC,
            paths.references_dir,
            report,
            force=force,
            assume_yes=assume_yes,
            dry_run=dry_run,
            backup=upgrade,
        )
    if paths.command_file is not None:
        command_src = COMMAND_SOURCES.get(agent)
        if command_src is None or not command_src.exists():
            report.errors.append(f"command source missing for {agent}: {command_src}")
        else:
            _install_file(
                command_src,
                paths.command_file,
                report,
                force=force,
                assume_yes=assume_yes,
                dry_run=dry_run,
                backup=upgrade,
            )
    return report


def uninstall_agent(
    agent: str, scope: str, project_root: Path, *, home: Optional[Path] = None, dry_run: bool = False
) -> InstallReport:
    report = InstallReport(agent=agent, scope=scope)
    paths = agent_paths(agent, scope, project_root, home=home)

    def remove(path: Path) -> None:
        if not path.exists():
            return
        if dry_run:
            report.removed.append(str(path))
            return
        try:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
            report.removed.append(str(path))
        except OSError as exc:
            report.errors.append(f"failed to remove {path}: {exc}")

    remove(paths.skill_dir)
    if paths.command_file is not None:
        # Only remove the command if it is ours (mentions the autodock skill).
        if paths.command_file.exists():
            try:
                text = paths.command_file.read_text(encoding="utf-8")
            except OSError:
                text = ""
            if "autodock" in text.lower():
                remove(paths.command_file)
    return report


def verify_agent(
    agent: str, scope: str, project_root: Path, *, home: Optional[Path] = None
) -> InstallReport:
    report = InstallReport(agent=agent, scope=scope)
    paths = agent_paths(agent, scope, project_root, home=home)
    skill = paths.skill_dir / "SKILL.md"
    if not skill.exists():
        report.errors.append(f"missing skill: {skill}")
    else:
        text = skill.read_text(encoding="utf-8")
        if "name: autodock" not in text:
            report.errors.append(f"skill frontmatter missing 'name: autodock' in {skill}")
        if "description:" not in text:
            report.errors.append(f"skill frontmatter missing 'description' in {skill}")
    if paths.command_file is not None:
        command = paths.command_file
        if not command.exists():
            report.errors.append(f"missing command: {command}")
        else:
            ctext = command.read_text(encoding="utf-8")
            if "$ARGUMENTS" not in ctext:
                report.errors.append(f"command does not use $ARGUMENTS: {command}")
            if "autodock" not in ctext.lower():
                report.errors.append(f"command does not reference autodock: {command}")
    return report


def _print_report(report: InstallReport, dry_run: bool) -> None:
    prefix = "[dry-run] " if dry_run else ""
    status = "OK" if report.ok else "ERROR"
    print(f"{prefix}{report.agent}/{report.scope}: {status}")
    for label, items in (
        ("written", report.written),
        ("up-to-date", report.up_to_date),
        ("skipped", report.skipped),
        ("removed", report.removed),
    ):
        for item in items:
            print(f"  {label}: {item}")
    for error in report.errors:
        print(f"  error: {error}", file=sys.stderr)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Install the AutoDOCK skill into AI coding agents")
    parser.add_argument("--agents", default="all", help="Comma-separated: opencode,claude,codex,all (default: all)")
    parser.add_argument("--scope", choices=["project", "user"], default="project", help="Install scope (default: project)")
    parser.add_argument("--project", default=".", help="Project root for --scope project (default: .)")
    parser.add_argument("--force", action="store_true", help="Overwrite existing files without prompting")
    parser.add_argument("--yes", action="store_true", help="Assume yes for overwrite prompts")
    parser.add_argument("--dry-run", action="store_true", help="Show what would change without writing")
    parser.add_argument("--upgrade", action="store_true", help="Back up existing files before replacing them")
    parser.add_argument("--uninstall", action="store_true", help="Remove installed skill and command")
    parser.add_argument("--verify", action="store_true", help="Verify an existing installation")
    args = parser.parse_args(argv)

    try:
        agents = supported_agents(args.agents)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    project_root = Path(args.project).expanduser().resolve()
    if not project_root.exists():
        print(f"error: project directory not found: {project_root}", file=sys.stderr)
        return 2

    if args.upgrade and not args.force and not args.dry_run:
        args.force = True  # upgrade always replaces, after backing up

    failures = 0
    for agent in agents:
        if args.verify:
            report = verify_agent(agent, args.scope, project_root)
        elif args.uninstall:
            report = uninstall_agent(agent, args.scope, project_root, dry_run=args.dry_run)
        else:
            report = install_agent(
                agent,
                args.scope,
                project_root,
                force=args.force,
                assume_yes=args.yes,
                dry_run=args.dry_run,
                upgrade=args.upgrade,
            )
        _print_report(report, args.dry_run)
        if not report.ok:
            failures += 1

    print("")
    if failures:
        print(f"Completed with {failures} agent(s) reporting errors.", file=sys.stderr)
        return 1
    action = "verified" if args.verify else "uninstalled" if args.uninstall else "installed"
    print(f"AutoDOCK {action} for: {', '.join(agents)} ({args.scope} scope).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
