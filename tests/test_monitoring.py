from __future__ import annotations

import json
from pathlib import Path

from autodock.deployment.docker_manager import CommandResult
from autodock.monitoring.monitor import Monitor, MonitorConfig


class FakeClient:
    def __init__(self, snapshots, available=True):
        self.snapshots = list(snapshots)
        self.last = self.snapshots[-1] if self.snapshots else []
        self.available = available
        self.restarted = []
        self.removed_volumes = []

    def daemon_reachable(self):
        return (self.available, "ok" if self.available else "no daemon")

    def compose_ps(self, compose_file):
        if self.snapshots:
            self.last = self.snapshots.pop(0)
        return self.last

    def restart_container(self, name):
        self.restarted.append(name)
        return CommandResult(["docker", "restart", name], 0, "", "")

    def remove_volume(self, name):  # must never be called by the monitor
        self.removed_volumes.append(name)
        return CommandResult([], 0, "", "")


UNHEALTHY = [{"Service": "web", "Name": "proj-web-1", "State": "running", "Health": "unhealthy"}]
HEALTHY = [{"Service": "web", "Name": "proj-web-1", "State": "running", "Health": "healthy"}]


def _config(tmp_path: Path, **kwargs) -> MonitorConfig:
    defaults = dict(
        compose_file=str(tmp_path / "docker-compose.yml"),
        interval=0,
        max_restarts=3,
        cooldown=60,
        state_file=str(tmp_path / "state.json"),
        log_file=str(tmp_path / "monitor.log"),
        echo=False,
    )
    defaults.update(kwargs)
    return MonitorConfig(**defaults)


def test_daemon_unavailable_is_reported(tmp_path: Path):
    monitor = Monitor(_config(tmp_path), FakeClient([], available=False))
    snapshot = monitor.check_once()
    assert snapshot["docker_available"] is False
    assert any("daemon unavailable" in issue for issue in snapshot["issues"])


def test_unhealthy_service_triggers_restart(tmp_path: Path):
    client = FakeClient([UNHEALTHY])
    monitor = Monitor(_config(tmp_path), client, clock=lambda: 0.0)
    snapshot = monitor.check_once()
    assert client.restarted == ["proj-web-1"]
    assert snapshot["recoveries"][0]["event"] == "restart_attempted"
    assert client.removed_volumes == []


def test_cooldown_prevents_restart_loop(tmp_path: Path):
    client = FakeClient([UNHEALTHY, UNHEALTHY, UNHEALTHY])
    now = [0.0]
    monitor = Monitor(_config(tmp_path, cooldown=60), client, clock=lambda: now[0])
    monitor.check_once()
    now[0] = 10.0
    monitor.check_once()
    assert len(client.restarted) == 1


def test_max_restarts_is_enforced(tmp_path: Path):
    client = FakeClient([UNHEALTHY] * 5)
    now = [0.0]
    monitor = Monitor(_config(tmp_path, max_restarts=2, cooldown=1), client, clock=lambda: now[0])
    for _ in range(4):
        monitor.check_once()
        now[0] += 10.0
    assert len(client.restarted) == 2


def test_healthy_service_resets_restart_budget(tmp_path: Path):
    client = FakeClient([UNHEALTHY, HEALTHY, UNHEALTHY])
    now = [0.0]
    monitor = Monitor(_config(tmp_path, max_restarts=1, cooldown=1), client, clock=lambda: now[0])
    monitor.check_once()
    now[0] += 10.0
    monitor.check_once()  # healthy resets budget
    now[0] += 10.0
    monitor.check_once()
    assert len(client.restarted) == 2


def test_run_writes_state_and_log(tmp_path: Path):
    client = FakeClient([UNHEALTHY])
    config = _config(tmp_path, iterations=1)
    monitor = Monitor(config, client, clock=lambda: 0.0, sleep_fn=lambda _s: None)
    history = monitor.run()
    assert len(history) == 1
    assert Path(config.state_file).exists()
    state = json.loads(Path(config.state_file).read_text())
    assert state["services"][0]["name"] == "web"
    log_lines = Path(config.log_file).read_text().strip().splitlines()
    assert any(json.loads(line)["event"] == "health_check" for line in log_lines)


def test_endpoint_failure_is_logged(tmp_path: Path):
    client = FakeClient([HEALTHY])
    config = _config(tmp_path, endpoints=[("web", "http://127.0.0.1:1/health")])
    monitor = Monitor(config, client, clock=lambda: 0.0)
    snapshot = monitor.check_once()
    assert snapshot["endpoints"]
    assert any("endpoint web failed" in issue for issue in snapshot["issues"])
