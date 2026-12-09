from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from autodock.deployment.docker_manager import (
    CommandResult,
    DeploymentEngine,
    DockerClient,
    DockerTimeoutError,
    DockerUnavailableError,
    _parse_ps,
)


class StubClient:
    def __init__(self, daemon=(True, "ok"), validate=(0, "", ""), build=(0, "", ""), up=(0, "", ""), ps=None):
        self.daemon = daemon
        self.validate = validate
        self.build = build
        self.up = up
        self.ps = ps or [{"Service": "web", "State": "running", "Health": "healthy"}]
        self.built = False
        self.upped = False

    def daemon_reachable(self):
        return self.daemon

    def compose_config_validate(self, compose_file):
        return CommandResult([], self.validate[0], self.validate[1], self.validate[2])

    def compose_build(self, compose_file, no_cache=False):
        self.built = True
        return CommandResult([], self.build[0], self.build[1], self.build[2])

    def compose_up(self, compose_file, detach=True):
        self.upped = True
        return CommandResult([], self.up[0], self.up[1], self.up[2])

    def compose_ps(self, compose_file):
        if callable(self.ps):
            return self.ps()
        return self.ps

    def compose_logs(self, compose_file, tail=100):
        return "recent logs"


def _compose(tmp_path: Path) -> Path:
    path = tmp_path / "docker-compose.yml"
    path.write_text("services: {}\n", encoding="utf-8")
    return path


def _engine(client, now=None):
    now = now or [0.0]
    return DeploymentEngine(
        client,
        sleep_fn=lambda s: now.__setitem__(0, now[0] + s),
        clock=lambda: now[0],
    )


def test_missing_compose_file_fails(tmp_path: Path):
    result = _engine(StubClient()).deploy(tmp_path / "missing.yml")
    assert result.success is False
    assert "not found" in result.error.lower()


def test_daemon_unavailable_fails(tmp_path: Path):
    compose = _compose(tmp_path)
    result = _engine(StubClient(daemon=(False, "no daemon"))).deploy(compose)
    assert result.success is False
    assert "daemon unavailable" in result.error.lower()


def test_validation_failure_aborts(tmp_path: Path):
    compose = _compose(tmp_path)
    client = StubClient(validate=(1, "", "bad config"))
    result = _engine(client).deploy(compose)
    assert result.success is False
    assert client.built is False
    assert not result.steps[-1]["ok"]


def test_build_failure_aborts(tmp_path: Path):
    compose = _compose(tmp_path)
    client = StubClient(build=(1, "", "build boom"))
    result = _engine(client).deploy(compose)
    assert result.success is False
    assert "build failed" in result.error.lower()
    assert client.upped is False


def test_up_failure_aborts(tmp_path: Path):
    compose = _compose(tmp_path)
    client = StubClient(up=(1, "", "up boom"))
    result = _engine(client).deploy(compose)
    assert result.success is False
    assert "deploy failed" in result.error.lower()


def test_successful_deployment_is_verified(tmp_path: Path):
    compose = _compose(tmp_path)
    result = _engine(StubClient()).deploy(compose, build=True)
    assert result.success is True
    assert result.verified is True
    assert result.error is None


def test_unhealthy_service_times_out(tmp_path: Path):
    compose = _compose(tmp_path)
    unhealthy = [{"Service": "web", "State": "exited", "Health": "unhealthy"}]
    result = _engine(StubClient(ps=unhealthy)).deploy(compose, wait_timeout=10, poll_interval=3)
    assert result.success is False
    assert "timed out" in result.error.lower()
    assert result.logs


def test_endpoint_verification_failure(tmp_path: Path, monkeypatch):
    compose = _compose(tmp_path)
    monkeypatch.setattr("autodock.utils.http_probe", lambda url, timeout=5.0: (False, "refused"))
    result = _engine(StubClient()).deploy(compose, endpoint_checks=[("web", "http://127.0.0.1:1/")])
    assert result.success is False
    assert result.verified is False


def test_endpoint_verification_success(tmp_path: Path, monkeypatch):
    compose = _compose(tmp_path)
    monkeypatch.setattr("autodock.utils.http_probe", lambda url, timeout=5.0: (True, "HTTP 200"))
    result = _engine(StubClient()).deploy(compose, endpoint_checks=[("web", "http://127.0.0.1:1/")])
    assert result.success is True
    assert result.verified is True


def test_missing_docker_binary_is_reported():
    def runner(args, timeout):
        raise DockerUnavailableError("docker not found")

    client = DockerClient(runner=runner)
    assert client.is_available() is False
    available, reason = client.daemon_reachable()
    assert available is False
    assert "docker not found" in reason


def test_timeout_is_reported():
    def runner(args, timeout):
        raise DockerTimeoutError("timed out")

    client = DockerClient(runner=runner)
    assert client.is_available() is False


def test_compose_config_validate_retries_from_compose_directory(tmp_path: Path, monkeypatch):
    compose = _compose(tmp_path)
    seen_cwds = []

    def fake_run(args, **kwargs):
        cwd = kwargs.get("cwd")
        seen_cwds.append(cwd)
        if cwd is None:
            return SimpleNamespace(returncode=1, stdout="", stderr="path translation error")
        return SimpleNamespace(returncode=0, stdout="services: {}", stderr="")

    monkeypatch.setattr("autodock.deployment.docker_manager.subprocess.run", fake_run)
    result = DockerClient().compose_config_validate(compose)
    assert result.ok
    assert str(compose.parent) in seen_cwds


def test_parse_compose_ps_formats():
    assert _parse_ps('[{"Service": "a"}, {"Service": "b"}]') == [{"Service": "a"}, {"Service": "b"}]
    assert _parse_ps('{"Service": "a"}') == [{"Service": "a"}]
    assert _parse_ps('{"Service": "a"}\n{"Service": "b"}\n') == [{"Service": "a"}, {"Service": "b"}]
    assert _parse_ps("not json") == []
