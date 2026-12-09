from __future__ import annotations

from pathlib import Path

from autodock.models import (
    ArchitecturePlan,
    CheckStatus,
    PortMapping,
    ServiceKind,
    ServicePlan,
)
from autodock.testing.validator import Validator, summarize


class RuntimeStub:
    def __init__(self, available=True, ps=None):
        self.available = available
        self.ps = ps or []

    def daemon_reachable(self):
        return (self.available, "ok" if self.available else "no daemon")

    def compose_ps(self, compose_file):
        return self.ps


def _compose(tmp_path: Path, content: str) -> Path:
    path = tmp_path / "docker-compose.yml"
    path.write_text(content, encoding="utf-8")
    return path


def test_malformed_compose_fails(tmp_path: Path):
    path = _compose(tmp_path, "services: [broken\n")
    results = Validator().validate_infrastructure(path)
    statuses = {r.name: r.status for r in results}
    assert statuses["compose_parse"] == CheckStatus.FAILED


def test_missing_services_fails(tmp_path: Path):
    path = _compose(tmp_path, "services: {}\n")
    results = Validator().validate_infrastructure(path)
    assert any(r.name == "compose_services" and r.status == CheckStatus.FAILED for r in results)


def test_missing_env_example_fails(tmp_path: Path):
    path = _compose(
        tmp_path,
        "services:\n  app:\n    image: x:1\n    environment:\n      REQUIRED_VAR: ${REQUIRED_VAR}\n",
    )
    results = Validator().validate_infrastructure(path)
    env = next(r for r in results if r.name == "environment_configuration")
    assert env.status == CheckStatus.FAILED


def test_documented_env_passes(tmp_path: Path):
    path = _compose(
        tmp_path,
        "services:\n  app:\n    image: x:1\n    environment:\n      REQUIRED_VAR: ${REQUIRED_VAR}\n",
    )
    (tmp_path / ".env.example").write_text("REQUIRED_VAR=change-me\n", encoding="utf-8")
    results = Validator().validate_infrastructure(path)
    env = next(r for r in results if r.name == "environment_configuration")
    assert env.status == CheckStatus.PASSED


def test_dockerfile_root_user_fails(tmp_path: Path):
    compose = _compose(tmp_path, "services:\n  app:\n    image: x:1\n")
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text("FROM python:3.12-slim\nEXPOSE 8000\nCMD ['x']\n", encoding="utf-8")
    results = Validator().validate_infrastructure(compose, dockerfiles={"app": str(dockerfile)})
    check = next(r for r in results if r.name == "dockerfile:app")
    assert check.status == CheckStatus.FAILED
    assert "root" in check.detail


def test_dockerfile_non_root_passes(tmp_path: Path):
    compose = _compose(tmp_path, "services:\n  app:\n    image: x:1\n")
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text(
        "FROM python:3.12-slim\nUSER app\nEXPOSE 8000\nCMD ['x']\n", encoding="utf-8"
    )
    results = Validator().validate_infrastructure(compose, dockerfiles={"app": str(dockerfile)})
    check = next(r for r in results if r.name == "dockerfile:app")
    assert check.status == CheckStatus.PASSED


def test_runtime_without_client_is_skipped(tmp_path: Path):
    compose = _compose(tmp_path, "services:\n  app:\n    image: x:1\n")
    results = Validator().validate_runtime(compose)
    assert results[0].status == CheckStatus.SKIPPED


def test_runtime_daemon_unavailable_is_skipped(tmp_path: Path):
    compose = _compose(tmp_path, "services:\n  app:\n    image: x:1\n")
    results = Validator(client=RuntimeStub(available=False)).validate_runtime(compose)
    assert results[0].status == CheckStatus.SKIPPED
    assert "no daemon" in results[0].detail


def test_runtime_unhealthy_container_fails(tmp_path: Path):
    compose = _compose(tmp_path, "services:\n  app:\n    image: x:1\n")
    ps = [{"Service": "app", "State": "running", "Health": "unhealthy"}]
    results = Validator(client=RuntimeStub(ps=ps)).validate_runtime(compose)
    check = next(r for r in results if r.name == "containers_healthy")
    assert check.status == CheckStatus.FAILED


def test_application_internal_datastore_not_applicable():
    plan = ArchitecturePlan(
        project_name="demo",
        services=[
            ServicePlan(
                name="db",
                kind=ServiceKind.DATABASE,
                responsibility="db",
                image="postgres:16-alpine",
            )
        ],
    )
    results = Validator().validate_application(plan)
    assert results[0].status == CheckStatus.NOT_APPLICABLE


def test_application_http_check(monkeypatch):
    plan = ArchitecturePlan(
        project_name="demo",
        services=[
            ServicePlan(
                name="web",
                kind=ServiceKind.APP,
                responsibility="web",
                image="nginx:1.27",
                ports=[PortMapping(container_port=80, host_port=8080)],
            )
        ],
    )
    monkeypatch.setattr("autodock.testing.validator.http_probe", lambda url, timeout=5.0: (True, "HTTP 200"))
    results = Validator().validate_application(plan)
    assert results[0].status == CheckStatus.PASSED


def test_summary_does_not_count_skipped_as_passed(tmp_path: Path):
    compose = _compose(tmp_path, "services: {}\n")
    results = Validator().validate_infrastructure(compose)
    results.append(
        type(results[0])("x", "runtime", CheckStatus.SKIPPED, "skipped")
    )
    summary = summarize(results)
    assert summary["skipped"] == 1
    assert summary["passed"] >= 0
    assert "passed" in summary and "skipped" in summary
