from __future__ import annotations

from pathlib import Path

import pytest
import re

import yaml

from autodock.architecture.planner import ArchitecturePlanner
from autodock.generator.infrastructure_generator import (
    InfrastructureExistsError,
    InfrastructureGenerator,
)
from autodock.scanner.repository_scanner import RepositoryScanner


def _plan(repo: Path):
    inventory = RepositoryScanner().scan(repo)
    return inventory, ArchitecturePlanner().plan(inventory)


def test_generate_python_infrastructure(python_repo: Path):
    _inventory, plan = _plan(python_repo)
    result = InfrastructureGenerator().generate(plan, python_repo)
    compose_path = Path(result.compose_file)
    assert compose_path.exists()
    compose = yaml.safe_load(compose_path.read_text())
    assert set(compose["services"]) >= {"postgres", "redis"}
    app_name = next(s.name for s in plan.services if s.kind.value == "app")
    assert compose["services"][app_name]["ports"] == ["127.0.0.1:8000:8000/tcp"]

    dockerfile = Path(result.dockerfiles[app_name])
    text = dockerfile.read_text()
    assert "FROM python:3.12-slim AS builder" in text
    assert "USER app" in text
    assert "EXPOSE 8000" in text
    assert 'CMD ["uvicorn", "main:app"' in text
    assert Path(result.env_example).read_text().count("POSTGRES_PASSWORD=change-me") == 1


def test_generate_node_multistage(node_repo: Path):
    _inventory, plan = _plan(node_repo)
    result = InfrastructureGenerator().generate(plan, node_repo)
    app_name = next(s.name for s in plan.services if s.kind.value == "app")
    text = Path(result.dockerfiles[app_name]).read_text()
    assert "FROM node:20-alpine AS deps" in text
    assert "FROM node:20-alpine AS runtime" in text
    assert "USER app" in text


def test_generate_refuses_to_overwrite_without_approval(python_repo: Path):
    _inventory, plan = _plan(python_repo)
    generator = InfrastructureGenerator()
    generator.generate(plan, python_repo)
    with pytest.raises(InfrastructureExistsError) as exc:
        generator.generate(plan, python_repo)
    assert exc.value.conflicts


def test_generate_overwrites_with_approval(python_repo: Path):
    _inventory, plan = _plan(python_repo)
    generator = InfrastructureGenerator()
    generator.generate(plan, python_repo)
    result = generator.generate(plan, python_repo, overwrite_approved=True)
    assert result.files


def test_existing_dockerignore_is_preserved(tmp_path: Path):
    (tmp_path / "requirements.txt").write_text("flask==3.0.0\n", encoding="utf-8")
    (tmp_path / "app.py").write_text("print('x')\n", encoding="utf-8")
    (tmp_path / ".dockerignore").write_text("custom-rule\n", encoding="utf-8")
    _inventory, plan = _plan(tmp_path)
    result = InfrastructureGenerator().generate(plan, tmp_path)
    assert (tmp_path / ".dockerignore").read_text() == "custom-rule\n"
    assert (tmp_path / ".dockerignore.autodock").exists()
    assert result.warnings


def test_build_context_is_portable_relative(python_repo: Path):
    _inventory, plan = _plan(python_repo)
    result = InfrastructureGenerator().generate(plan, python_repo)
    compose = yaml.safe_load(Path(result.compose_file).read_text(encoding="utf-8"))
    app_name = next(s.name for s in plan.services if s.kind.value == "app")
    context = compose["services"][app_name]["build"]["context"]
    # Must be portable (no Windows drive / machine-specific absolute path).
    assert not re.match(r"^[A-Za-z]:[\\/]", str(context))
    assert not str(context).startswith("\\\\")
    # And must resolve to the actual project root from compose location.
    compose_dir = Path(result.compose_file).parent
    resolved = (compose_dir / context).resolve()
    assert resolved == python_repo.resolve()


def test_output_directory_permission_error(python_repo: Path):
    _inventory, plan = _plan(python_repo)
    output_file = write_blocking_file(python_repo)
    with pytest.raises(OSError):
        InfrastructureGenerator().generate(plan, python_repo, output_dir=output_file)


def write_blocking_file(repo: Path) -> Path:
    path = repo / "not-a-dir"
    path.write_text("x", encoding="utf-8")
    return path
