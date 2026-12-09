from __future__ import annotations

import json
from pathlib import Path

import autodock.cli as cli


class UnavailableDocker:
    def daemon_reachable(self):
        return (False, "no daemon")

    def is_available(self):
        return False

    def compose_ps(self, compose_file):
        return []


def test_scan_command_writes_inventory(python_repo: Path):
    assert cli.main(["scan", str(python_repo)]) == 0
    assert (python_repo / "autodock-out" / "autodock-inventory.json").exists()


def test_scan_invalid_repository_returns_failure(tmp_path: Path):
    assert cli.main(["scan", str(tmp_path / "nope")]) == 1


def test_generate_command(python_repo: Path):
    assert cli.main(["generate", str(python_repo), "--non-interactive"]) == 0
    assert (python_repo / "autodock-out" / "docker-compose.yml").exists()


def test_generate_conflict_requires_approval(python_repo: Path):
    assert cli.main(["generate", str(python_repo), "--non-interactive"]) == 0
    assert cli.main(["generate", str(python_repo), "--non-interactive"]) == 2


def test_deploy_without_compose_returns_failure(python_repo: Path, monkeypatch):
    monkeypatch.setattr(cli, "DockerClient", lambda *a, **k: UnavailableDocker())
    assert cli.main(["deploy", str(python_repo), "--approve-risky"]) == 1


def test_test_command_without_docker(python_repo: Path, monkeypatch):
    assert cli.main(["generate", str(python_repo), "--non-interactive"]) == 0
    monkeypatch.setattr(cli, "DockerClient", lambda *a, **k: UnavailableDocker())
    assert cli.main(["test", str(python_repo)]) == 0


def test_run_full_workflow_without_docker(python_repo: Path, monkeypatch):
    monkeypatch.setattr(cli, "DockerClient", lambda *a, **k: UnavailableDocker())
    code = cli.main(["run", str(python_repo), "--approve-risky"])
    assert code == 3  # docker unavailable, but report still produced
    assert (python_repo / "autodock-out" / "AUTODOCK_REPORT.md").exists()
    assert (python_repo / "autodock-out" / "AUTODOCK_REPORT.json").exists()


def test_run_denied_deploy_still_reports(python_repo: Path, monkeypatch):
    monkeypatch.setattr(cli, "DockerClient", lambda *a, **k: UnavailableDocker())
    code = cli.main(["run", str(python_repo), "--non-interactive"])
    assert code == 2
    assert (python_repo / "autodock-out" / "AUTODOCK_REPORT.md").exists()


def test_report_command(python_repo: Path, monkeypatch):
    assert cli.main(["generate", str(python_repo), "--non-interactive"]) == 0
    monkeypatch.setattr(cli, "DockerClient", lambda *a, **k: UnavailableDocker())
    assert cli.main(["report", str(python_repo)]) == 0
    assert (python_repo / "autodock-out" / "AUTODOCK_REPORT.md").exists()


def test_scan_json_stdout_is_pure_json(python_repo: Path, capsys):
    assert cli.main(["scan", str(python_repo), "--json"]) == 0
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["project_name"] == python_repo.name
    assert "written to" in captured.err


def test_plan_json_stdout_is_pure_json(python_repo: Path, capsys):
    assert cli.main(["plan", str(python_repo), "--json"]) == 0
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["services"]
    assert "written to" in captured.err
