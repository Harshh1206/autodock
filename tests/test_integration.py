"""Integration tests that require a real Docker daemon.

They are skipped unless ``AUTODOCK_DOCKER_INTEGRATION=1`` is set, so the normal
unit-test suite never needs Docker.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from autodock.architecture.planner import ArchitecturePlanner
from autodock.deployment.docker_manager import DeploymentEngine, DockerClient
from autodock.generator.infrastructure_generator import InfrastructureGenerator
from autodock.scanner.repository_scanner import RepositoryScanner

pytestmark = pytest.mark.integration

requires_docker = pytest.mark.skipif(
    os.environ.get("AUTODOCK_DOCKER_INTEGRATION") != "1",
    reason="set AUTODOCK_DOCKER_INTEGRATION=1 to run Docker integration tests",
)


@requires_docker
def test_docker_daemon_available():
    assert DockerClient().is_available(), "Docker daemon is not reachable"


@requires_docker
def test_generate_validate_build(tmp_path: Path):
    (tmp_path / "requirements.txt").write_text("flask==3.0.0\n", encoding="utf-8")
    (tmp_path / "app.py").write_text(
        "from flask import Flask\napp=Flask(__name__)\n@app.get('/')\ndef x(): return 'ok'\n",
        encoding="utf-8",
    )
    inventory = RepositoryScanner().scan(tmp_path)
    plan = ArchitecturePlanner().plan(inventory)
    result = InfrastructureGenerator().generate(plan, tmp_path)
    client = DockerClient()
    validation = client.compose_config_validate(Path(result.compose_file))
    assert validation.ok, validation.output
