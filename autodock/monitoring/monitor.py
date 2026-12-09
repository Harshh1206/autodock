"""Lightweight persistent monitoring service.

Runs independently of the AI agent: a normal long-lived Python process that
polls container health and application endpoints, writes structured state and
logs, and performs *safe* recovery (bounded restarts with cooldowns). It never
deletes volumes, never rebuilds images, and never removes services.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..deployment.docker_manager import (
    DockerClient,
    DockerError,
    _ps_health,
    _ps_name,
    _ps_state,
)
from ..utils import ensure_dir, http_probe, utc_now_iso


@dataclass
class MonitorConfig:
    compose_file: str
    interval: float = 30.0
    max_restarts: int = 3
    cooldown: float = 60.0
    endpoints: List[Tuple[str, str]] = field(default_factory=list)
    state_file: str = "autodock-monitor-state.json"
    log_file: str = "autodock-monitor.log"
    iterations: Optional[int] = None
    restart_unhealthy: bool = True
    echo: bool = True


class Monitor:
    def __init__(
        self,
        config: MonitorConfig,
        client: DockerClient,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.config = config
        self.client = client
        self._sleep = sleep_fn
        self._clock = clock
        self._restarts: Dict[str, Dict[str, float]] = {}
        self.recovery_history: List[Dict[str, Any]] = []

    # ------------------------------------------------------------------- single
    def check_once(self) -> Dict[str, Any]:
        snapshot: Dict[str, Any] = {
            "timestamp": utc_now_iso(),
            "compose_file": self.config.compose_file,
            "docker_available": False,
            "services": [],
            "endpoints": [],
            "issues": [],
            "recoveries": [],
        }

        available, reason = self.client.daemon_reachable()
        snapshot["docker_available"] = available
        if not available:
            snapshot["issues"].append(f"docker daemon unavailable: {reason}")
            return snapshot

        try:
            ps = self.client.compose_ps(Path(self.config.compose_file))
        except DockerError as exc:
            snapshot["issues"].append(f"unable to list services: {exc}")
            return snapshot

        unhealthy: List[Dict[str, Any]] = []
        for entry in ps:
            record = {
                "name": _ps_name(entry),
                "state": _ps_state(entry) or "unknown",
                "health": _ps_health(entry) or "none",
            }
            snapshot["services"].append(record)
            state = record["state"]
            health = record["health"]
            if state not in {"", "running", "up"} or health not in {"", "none", "healthy", "running"}:
                unhealthy.append(entry)
                snapshot["issues"].append(
                    f"{record['name']} state={record['state']} health={record['health']}"
                )

        for name, url in self.config.endpoints:
            ok, detail = http_probe(url, timeout=5.0)
            snapshot["endpoints"].append({"name": name, "url": url, "ok": ok, "detail": detail})
            if not ok:
                snapshot["issues"].append(f"endpoint {name} failed: {detail}")

        healthy_names = {
            _ps_name(entry)
            for entry in ps
            if _ps_state(entry) in {"", "running", "up"}
            and _ps_health(entry) in {"", "none", "healthy", "running"}
        }
        for name in healthy_names:
            self._restarts.pop(name, None)

        if self.config.restart_unhealthy:
            for entry in unhealthy:
                recovery = self._maybe_restart(entry)
                if recovery:
                    snapshot["recoveries"].append(recovery)
                    self.recovery_history.append(recovery)

        return snapshot

    def _maybe_restart(self, entry: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        service = _ps_name(entry)
        target = str(entry.get("Name") or entry.get("name") or service)
        now = self._clock()
        state = self._restarts.setdefault(service, {"count": 0.0, "last": -1e9})

        if state["count"] >= self.config.max_restarts:
            self._emit_event(
                {
                    "timestamp": utc_now_iso(),
                    "event": "restart_limit_reached",
                    "service": service,
                    "detail": f"max_restarts={self.config.max_restarts} reached; no further restarts",
                }
            )
            return None
        if now - state["last"] < self.config.cooldown:
            return None

        state["last"] = now
        state["count"] += 1
        try:
            result = self.client.restart_container(target)
        except DockerError as exc:
            event = {
                "timestamp": utc_now_iso(),
                "event": "restart_failed",
                "service": service,
                "detail": str(exc),
            }
            self._emit_event(event)
            return event

        event = {
            "timestamp": utc_now_iso(),
            "event": "restart_attempted" if result.ok else "restart_failed",
            "service": service,
            "attempt": int(state["count"]),
            "detail": result.output,
        }
        self._emit_event(event)
        return event

    # ------------------------------------------------------------------- loop
    def run(self, iterations: Optional[int] = None) -> List[Dict[str, Any]]:
        iterations = self.config.iterations if iterations is None else iterations
        history: List[Dict[str, Any]] = []
        completed = 0
        try:
            while iterations is None or completed < iterations:
                snapshot = self.check_once()
                history.append(snapshot)
                self._write_state(snapshot)
                self._emit_event(
                    {
                        "timestamp": snapshot["timestamp"],
                        "event": "health_check",
                        "issues": snapshot["issues"],
                        "services": snapshot["services"],
                    }
                )
                completed += 1
                if iterations is not None and completed >= iterations:
                    break
                self._sleep(self.config.interval)
        except KeyboardInterrupt:
            self._emit_event({"timestamp": utc_now_iso(), "event": "monitor_stopped", "detail": "interrupted"})
        return history

    # ------------------------------------------------------------------- output
    def _write_state(self, snapshot: Dict[str, Any]) -> None:
        path = Path(self.config.state_file)
        ensure_dir(path.parent)
        path.write_text(json.dumps(snapshot, indent=2) + "\n", encoding="utf-8")

    def _emit_event(self, event: Dict[str, Any]) -> None:
        path = Path(self.config.log_file)
        ensure_dir(path.parent)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event) + "\n")
        if self.config.echo:
            try:
                print(json.dumps(event))
            except OSError:  # pragma: no cover - stdout closed
                pass
