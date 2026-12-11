#!/usr/bin/env python3
"""Cross-platform installer for AutoDOCK.

Creates a local virtual environment, installs runtime + test dependencies and
installs AutoDOCK in editable mode. No sudo/apt is required.

Usage:
    python scripts/install.py [--venv .venv] [--no-dev]
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run(args, **kwargs) -> None:
    print("+", " ".join(str(a) for a in args))
    subprocess.run([str(a) for a in args], check=True, **kwargs)


def venv_python(venv_dir: Path) -> Path:
    if os.name == "nt":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def has_pip(python: Path) -> bool:
    result = subprocess.run(
        [str(python), "-m", "pip", "--version"],
        capture_output=True,
        text=True, encoding='utf-8', errors='replace',
        check=False,
    )
    return result.returncode == 0


def ensure_pip(python: Path) -> None:
    if has_pip(python):
        return
    print("pip is missing; bootstrapping with get-pip.py ...")
    import tempfile
    import urllib.request

    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "get-pip.py"
        urllib.request.urlretrieve("https://bootstrap.pypa.io/get-pip.py", target)  # noqa: S310
        run([python, target])


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Install AutoDOCK into a local virtual environment")
    parser.add_argument("--venv", default=".venv", help="Virtual environment directory (default: .venv)")
    parser.add_argument("--no-dev", action="store_true", help="Skip test/lint dependencies")
    parser.add_argument(
        "--agents",
        default=None,
        help="Also install the skill into agents (opencode,claude,codex,all). "
        "See scripts/install_agents.py for scopes and options.",
    )
    parser.add_argument("--agent-scope", choices=["project", "user"], default="project", help="Scope for --agents")
    args = parser.parse_args(argv)

    venv_dir = (ROOT / args.venv).resolve() if not Path(args.venv).is_absolute() else Path(args.venv)
    if not venv_dir.exists():
        print(f"Creating virtual environment at {venv_dir}")
        try:
            venv.create(venv_dir, with_pip=True)
        except Exception:  # noqa: BLE001 - some distros lack ensurepip
            venv.EnvBuilder(with_pip=False).create(venv_dir)

    python = venv_python(venv_dir)
    if not python.exists():
        print(f"error: virtual environment python not found at {python}", file=sys.stderr)
        return 1

    ensure_pip(python)
    run([python, "-m", "pip", "install", "--upgrade", "pip", "setuptools", "wheel"])
    run([python, "-m", "pip", "install", "-e", "."])
    if not args.no_dev:
        run([python, "-m", "pip", "install", "pytest", "pyyaml"])

    print("")
    print("AutoDOCK installed.")
    if os.name == "nt":
        print(f"Run: {venv_dir}\\Scripts\\autodock.exe --help")
    else:
        print(f"Run: {venv_dir}/bin/autodock --help")
        print(f"Or:  {python} scripts/autodock.py --help")

    if args.agents:
        install_agents = ROOT / "scripts" / "install_agents.py"
        run([python, install_agents, "--agents", args.agents, "--scope", args.agent_scope, "--project", ROOT])
    else:
        print("")
        print("Install the agent skill/commands with:")
        print(f"  {python} scripts/install_agents.py --agents all --scope project")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
