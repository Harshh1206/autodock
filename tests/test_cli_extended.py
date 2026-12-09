from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import autodock.cli as cli


class UnavailableDocker:
    def daemon_reachable(self):
        return (False, "no daemon")

    def is_available(self):
        return False

    def compose_ps(self, compose_file):
        return []


class FakeDocker:
    """Flexible stand-in that records risky calls without touching Docker."""

    def __init__(self, ps=None, config_ok=True, down_ok=True):
        self.ps = ps or []
        self.config_ok = config_ok
        self.down_ok = down_ok
        self.down_calls = []

    def daemon_reachable(self):
        return (True, "ok")

    def is_available(self):
        return True

    def compose_ps(self, compose_file):
        return self.ps

    def compose_config_validate(self, compose_file):
        return SimpleNamespace(ok=self.config_ok, output="ok" if self.config_ok else "invalid")

    def compose_down(self, compose_file, remove_volumes=False, remove_orphans=True):
        self.down_calls.append(
            {"compose": str(compose_file), "remove_volumes": remove_volumes, "remove_orphans": remove_orphans}
        )
        return SimpleNamespace(ok=self.down_ok, output="stopped" if self.down_ok else "boom")


def _generate(repo: Path) -> None:
    assert cli.main(["generate", str(repo), "--non-interactive"]) == 0


def test_validate_command_writes_artifact(python_repo: Path, monkeypatch):
    _generate(python_repo)
    monkeypatch.setattr(cli, "DockerClient", lambda *a, **k: FakeDocker())
    assert cli.main(["validate", str(python_repo)]) == 0
    artifact = python_repo / "autodock-out" / "validation.json"
    assert artifact.exists()
    payload = json.loads(artifact.read_text(encoding="utf-8"))
    assert payload["summary"]["failed"] == 0
    assert payload["summary"]["total"] >= 1


def test_validate_missing_compose_returns_failure(python_repo: Path):
    assert cli.main(["validate", str(python_repo)]) == 1


def test_validate_detects_bad_config(python_repo: Path, monkeypatch):
    _generate(python_repo)
    monkeypatch.setattr(cli, "DockerClient", lambda *a, **k: FakeDocker(config_ok=False))
    assert cli.main(["validate", str(python_repo)]) == 1


def test_status_without_docker(python_repo: Path, monkeypatch):
    _generate(python_repo)
    monkeypatch.setattr(cli, "DockerClient", lambda *a, **k: UnavailableDocker())
    assert cli.main(["status", str(python_repo)]) == 3


def test_status_reports_services(python_repo: Path, monkeypatch, capsys):
    _generate(python_repo)
    ps = [{"Service": "web", "State": "running", "Health": "healthy", "RestartCount": 0}]
    monkeypatch.setattr(cli, "DockerClient", lambda *a, **k: FakeDocker(ps=ps))
    assert cli.main(["status", str(python_repo)]) == 0
    out = capsys.readouterr().out
    assert "web" in out
    assert "healthy" in out


def test_status_json(python_repo: Path, monkeypatch, capsys):
    _generate(python_repo)
    capsys.readouterr()  # discard generate output
    ps = [{"Service": "web", "State": "running", "Health": "healthy", "RestartCount": 2}]
    monkeypatch.setattr(cli, "DockerClient", lambda *a, **k: FakeDocker(ps=ps))
    assert cli.main(["status", str(python_repo), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["services"][0]["name"] == "web"
    assert payload["services"][0]["restart_count"] == 2


def test_stop_requires_approval(python_repo: Path, monkeypatch):
    _generate(python_repo)
    fake = FakeDocker()
    monkeypatch.setattr(cli, "DockerClient", lambda *a, **k: fake)
    assert cli.main(["stop", str(python_repo), "--non-interactive"]) == 2
    assert fake.down_calls == []


def test_stop_preserves_volumes(python_repo: Path, monkeypatch):
    _generate(python_repo)
    fake = FakeDocker()
    monkeypatch.setattr(cli, "DockerClient", lambda *a, **k: fake)
    assert cli.main(["stop", str(python_repo), "--approve-risky"]) == 0
    assert len(fake.down_calls) == 1
    assert fake.down_calls[0]["remove_volumes"] is False


def test_stop_daemon_unavailable(python_repo: Path, monkeypatch):
    _generate(python_repo)
    monkeypatch.setattr(cli, "DockerClient", lambda *a, **k: UnavailableDocker())
    assert cli.main(["stop", str(python_repo), "--approve-risky"]) == 3


def test_stop_missing_compose(python_repo: Path):
    assert cli.main(["stop", str(python_repo), "--approve-risky"]) == 1


def test_stop_reports_failure(python_repo: Path, monkeypatch):
    _generate(python_repo)
    monkeypatch.setattr(cli, "DockerClient", lambda *a, **k: FakeDocker(down_ok=False))
    assert cli.main(["stop", str(python_repo), "--approve-risky"]) == 1


@pytest.mark.parametrize("argv", [["bogus"], []])
def test_invalid_arguments_exit_with_usage_error(argv):
    with pytest.raises(SystemExit) as exc:
        cli.main(argv)
    assert exc.value.code == 2
