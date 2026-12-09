from __future__ import annotations

from pathlib import Path

from autodock.architecture.planner import ArchitecturePlanner
from autodock.models import DetectedService, RepositoryInventory, ServiceKind
from autodock.scanner.repository_scanner import RepositoryScanner


def test_plan_includes_detected_datastores(python_repo: Path):
    inventory = RepositoryScanner().scan(python_repo)
    plan = ArchitecturePlanner().plan(inventory)
    names = {s.name for s in plan.services}
    assert any(s.kind == ServiceKind.APP for s in plan.services)
    assert "postgres" in names
    assert "redis" in names

    postgres = plan.service("postgres")
    assert postgres is not None
    assert postgres.internal is True
    assert all(not p.published for p in postgres.ports)
    assert postgres.volumes

    app = next(s for s in plan.services if s.kind == ServiceKind.APP)
    assert "postgres" in app.depends_on
    assert "redis" in app.depends_on
    assert "DATABASE_URL" in app.environment


def test_plan_does_not_invent_datastores(tmp_path: Path):
    repository = RepositoryInventory(root=str(tmp_path), project_name="simple")
    repository.services = [
        DetectedService(name="simple", language="Python", framework="Flask", port=5000)
    ]
    plan = ArchitecturePlanner().plan(repository)
    assert [s.kind for s in plan.services] == [ServiceKind.APP]
    assert plan.volumes == {}


def test_plan_records_existing_infrastructure_risk(python_repo: Path):
    (python_repo / "Dockerfile").write_text("FROM python:3.12-slim\n", encoding="utf-8")
    inventory = RepositoryScanner().scan(python_repo)
    plan = ArchitecturePlanner().plan(inventory)
    assert any("Existing Docker infrastructure" in risk for risk in plan.risks)


def test_endpoint_checks_only_for_published_app_ports(python_repo: Path):
    inventory = RepositoryScanner().scan(python_repo)
    plan = ArchitecturePlanner().plan(inventory)
    checks = ArchitecturePlanner.endpoint_checks(plan)
    assert checks
    assert all(url.startswith("http://127.0.0.1:") for _name, url in checks)
    internal = {s.name for s in plan.services if s.internal}
    assert not any(name in internal for name, _url in checks)
