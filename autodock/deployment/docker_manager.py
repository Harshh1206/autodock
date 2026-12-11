"""Safe Docker/Compose execution and the deployment engine.

All Docker interaction goes through argument lists (never a shell string), is
bounded by timeouts, and captures stdout/stderr so failures can be reported
with useful context. The engine never reports a successful deployment unless
post-deploy verification actually passes.
"""

from __future__ import annotations

import json
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from ..models import to_dict


@dataclass
class CommandResult:
    args: List[str]
    returncode: int
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out

    @property
    def output(self) -> str:
        return (self.stdout + "\n" + self.stderr).strip()

    def to_dict(self) -> Dict[str, Any]:
        return to_dict(self)


class DockerError(RuntimeError):
    pass


class DockerUnavailableError(DockerError):
    """Docker binary missing or the daemon is not reachable."""


class DockerTimeoutError(DockerError):
    def __init__(self, message: str, result: Optional[CommandResult] = None):
        super().__init__(message)
        self.result = result


class DockerCommandError(DockerError):
    def __init__(self, message: str, result: CommandResult):
        super().__init__(message)
        self.result = result


def _decode_output(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    # text=True can still raise/produce mojibake on some locales; normalize.
    return str(value)


def _default_runner(args: List[str], timeout: float, cwd: Optional[str] = None) -> CommandResult:
    try:
        completed = subprocess.run(
            args,
            capture_output=True,
            text=False,  # decode ourselves to avoid Windows cp1252 crashes
            timeout=timeout,
            check=False,
            cwd=cwd,
        )
    except FileNotFoundError as exc:
        raise DockerUnavailableError(
            f"Executable not found: {args[0]!r}. Is Docker installed and on PATH?"
        ) from exc
    except subprocess.TimeoutExpired as exc:
        stdout = _decode_output(exc.stdout)
        stderr = _decode_output(exc.stderr)
        result = CommandResult(list(args), -1, stdout, stderr, timed_out=True)
        raise DockerTimeoutError(
            f"Command timed out after {timeout}s: {' '.join(args)}", result
        ) from exc
    return CommandResult(
        list(args),
        completed.returncode,
        _decode_output(completed.stdout),
        _decode_output(completed.stderr),
    )


def _normalize(result: Any) -> CommandResult:
    if isinstance(result, CommandResult):
        return result
    stdout = getattr(result, "stdout", "") or ""
    stderr = getattr(result, "stderr", "") or ""
    return CommandResult(
        args=[],
        returncode=getattr(result, "returncode", 1),
        stdout=stdout,
        stderr=stderr,
        timed_out=getattr(result, "timed_out", False),
    )


class DockerClient:
    def __init__(
        self,
        docker_bin: str = "docker",
        compose_bin: Sequence[str] = ("docker", "compose"),
        timeout: float = 180.0,
        runner: Optional[Callable[[List[str], float], CommandResult]] = None,
    ) -> None:
        self.docker_bin = docker_bin
        self.compose_bin = list(compose_bin)
        self.timeout = timeout
        self._runner = runner or _default_runner

    def _run(self, args: List[str], timeout: Optional[float] = None, cwd: Optional[str] = None) -> CommandResult:
        timeout_value = timeout or self.timeout
        # The default runner can change directory (used for path-portable Compose
        # validation). Custom runners keep their two-argument contract.
        if cwd is not None and self._runner is _default_runner:
            return _normalize(_default_runner(args, timeout_value, cwd=cwd))
        return _normalize(self._runner(args, timeout_value))

    def run(self, args: List[str], timeout: Optional[float] = None) -> CommandResult:
        return self._run(args, timeout)

    def is_available(self, timeout: float = 10.0) -> bool:
        try:
            result = self._run([self.docker_bin, "info"], timeout)
        except DockerError:
            return False
        return result.ok

    def daemon_reachable(self) -> Tuple[bool, str]:
        try:
            result = self._run([self.docker_bin, "info"], 10.0)
        except DockerError as exc:
            return (False, str(exc))
        if result.ok:
            return (True, "docker daemon reachable")
        detail = result.output.strip() or "docker daemon not reachable"
        lines = [line for line in detail.splitlines() if line.strip()]
        if len(detail) > 500:
            detail = " | ".join(lines[-5:])[:500]
        return (False, detail)

    def compose_config(self, compose_file: Path) -> CommandResult:
        return self._run(self.compose_bin + ["-f", str(compose_file), "config"])

    def compose_config_validate(self, compose_file: Path) -> CommandResult:
        compose_file = Path(compose_file)
        result = self._run(self.compose_bin + ["-f", str(compose_file), "config", "--quiet"])
        if result.ok:
            return result
        # Retry relative to the compose directory. On hosts where the Docker
        # binary cannot translate an absolute POSIX path (e.g. Windows docker.exe
        # invoked from WSL), a relative filename plus cwd still resolves.
        if compose_file.is_absolute():
            cwd = str(compose_file.parent)
            retry_quiet = self._run(
                self.compose_bin + ["-f", compose_file.name, "config", "--quiet"], cwd=cwd
            )
            if retry_quiet.ok:
                return retry_quiet
            retry_full = self._run(self.compose_bin + ["-f", compose_file.name, "config"], cwd=cwd)
            if retry_full.ok:
                return retry_full
            return retry_quiet
        return self._run(self.compose_bin + ["-f", str(compose_file), "config"])

    def compose_build(
        self, compose_file: Path, services: Optional[Sequence[str]] = None, no_cache: bool = False
    ) -> CommandResult:
        args = self.compose_bin + ["-f", str(compose_file), "build"]
        if no_cache:
            args.append("--no-cache")
        if services:
            args.extend(services)
        return self._run(args, timeout=max(self.timeout, 900.0))

    def compose_up(
        self,
        compose_file: Path,
        detach: bool = True,
        build: bool = False,
        services: Optional[Sequence[str]] = None,
    ) -> CommandResult:
        args = self.compose_bin + ["-f", str(compose_file), "up"]
        if detach:
            args.append("-d")
        if build:
            args.append("--build")
        if services:
            args.extend(services)
        return self._run(args, timeout=max(self.timeout, 600.0))

    def compose_down(
        self,
        compose_file: Path,
        remove_volumes: bool = False,
        remove_orphans: bool = True,
    ) -> CommandResult:
        args = self.compose_bin + ["-f", str(compose_file), "down"]
        if remove_orphans:
            args.append("--remove-orphans")
        if remove_volumes:
            args.append("--volumes")
        return self._run(args)

    def compose_ps(self, compose_file: Path) -> List[Dict[str, Any]]:
        result = self._run(
            self.compose_bin + ["-f", str(compose_file), "ps", "--format", "json"]
        )
        if not result.ok:
            raise DockerCommandError(
                f"docker compose ps failed: {result.output}", result
            )
        return _parse_ps(result.stdout)

    def compose_logs(self, compose_file: Path, tail: int = 100) -> str:
        result = self._run(
            self.compose_bin + ["-f", str(compose_file), "logs", "--no-color", "--tail", str(tail)]
        )
        return result.output

    def container_inspect(self, name: str) -> Dict[str, Any]:
        result = self._run([self.docker_bin, "inspect", name])
        if not result.ok:
            raise DockerCommandError(f"docker inspect {name} failed: {result.output}", result)
        try:
            data = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise DockerCommandError(f"Unable to parse docker inspect output: {exc}", result) from exc
        return data[0] if isinstance(data, list) and data else data

    def container_health(self, name: str) -> Dict[str, Any]:
        inspect = self.container_inspect(name)
        state = inspect.get("State", {}) if isinstance(inspect, dict) else {}
        health = state.get("Health") or {}
        return {
            "name": name,
            "status": state.get("Status", "unknown"),
            "running": bool(state.get("Running", False)),
            "health": health.get("Status", "none"),
            "restart_count": int(inspect.get("RestartCount", 0) or 0),
            "exit_code": state.get("ExitCode"),
        }

    def restart_container(self, name: str) -> CommandResult:
        return self._run([self.docker_bin, "restart", name])

    def remove_image(self, image: str) -> CommandResult:
        return self._run([self.docker_bin, "rmi", image])

    def remove_volume(self, volume: str) -> CommandResult:
        return self._run([self.docker_bin, "volume", "rm", volume])


def _parse_ps(stdout: str) -> List[Dict[str, Any]]:
    text = (stdout or "").strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
        if isinstance(parsed, list):
            return [item for item in parsed if isinstance(item, dict)]
        if isinstance(parsed, dict):
            return [parsed]
    except json.JSONDecodeError:
        pass
    rows: List[Dict[str, Any]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            rows.append(item)
    return rows


def _ps_health(entry: Dict[str, Any]) -> str:
    value = (
        entry.get("Health")
        or entry.get("health")
        or (entry.get("State") if isinstance(entry.get("State"), str) else "")
        or ""
    )
    return str(value).lower()


def _ps_state(entry: Dict[str, Any]) -> str:
    for key in ("State", "state", "Status", "status"):
        value = entry.get(key)
        if isinstance(value, str) and value:
            return value.lower()
    return ""


def _ps_name(entry: Dict[str, Any]) -> str:
    return str(entry.get("Service") or entry.get("service") or entry.get("Name") or entry.get("name") or "?")


@dataclass
class DeploymentResult:
    success: bool = False
    verified: bool = False
    error: Optional[str] = None
    steps: List[Dict[str, Any]] = field(default_factory=list)
    services: List[Dict[str, Any]] = field(default_factory=list)
    logs: str = ""
    compose_file: Optional[str] = None

    def add_step(self, name: str, ok: bool, detail: str = "") -> None:
        self.steps.append({"step": name, "ok": ok, "detail": detail})

    def to_dict(self) -> Dict[str, Any]:
        return to_dict(self)


class DeploymentEngine:
    def __init__(
        self,
        client: DockerClient,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.client = client
        self._sleep = sleep_fn
        self._clock = clock

    def deploy(
        self,
        compose_file: Path,
        build: bool = True,
        wait_timeout: float = 120.0,
        poll_interval: float = 3.0,
        endpoint_checks: Optional[List[Tuple[str, str]]] = None,
        no_cache: bool = False,
    ) -> DeploymentResult:
        compose_file = Path(compose_file)
        result = DeploymentResult(compose_file=str(compose_file))

        if not compose_file.exists():
            result.error = f"Compose file not found: {compose_file}"
            result.add_step("compose_file_exists", False, result.error)
            return result
        result.add_step("compose_file_exists", True)

        available, reason = self.client.daemon_reachable()
        if not available:
            result.error = f"Docker daemon unavailable: {reason}"
            result.add_step("docker_daemon", False, result.error)
            return result
        result.add_step("docker_daemon", True, reason)

        try:
            validate = self.client.compose_config_validate(compose_file)
        except DockerError as exc:
            result.error = str(exc)
            result.add_step("compose_validate", False, result.error)
            return result
        if not validate.ok:
            result.error = f"Compose validation failed: {validate.output}"
            result.add_step("compose_validate", False, result.error)
            return result
        result.add_step("compose_validate", True)

        if build:
            try:
                build_result = self.client.compose_build(compose_file, no_cache=no_cache)
            except DockerError as exc:
                result.error = f"Build failed: {exc}"
                result.add_step("build", False, result.error)
                return result
            if not build_result.ok:
                result.error = f"Build failed: {build_result.output}"
                result.add_step("build", False, result.error)
                return result
            result.add_step("build", True)

        try:
            up_result = self.client.compose_up(compose_file, detach=True)
        except DockerError as exc:
            result.error = f"Deploy failed: {exc}"
            result.add_step("up", False, result.error)
            return result
        if not up_result.ok:
            result.error = f"Deploy failed: {up_result.output}"
            result.add_step("up", False, result.error)
            return result
        result.add_step("up", True)

        healthy, services, detail = self.wait_for_healthy(
            compose_file, timeout=wait_timeout, poll_interval=poll_interval
        )
        result.services = services
        result.add_step("health_wait", healthy, detail)
        if not healthy:
            result.error = detail
            result.logs = self._safe_logs(compose_file)
            return result

        if endpoint_checks:
            verified, verify_detail = self._verify_endpoints(endpoint_checks)
            result.add_step("endpoint_verification", verified, verify_detail)
            if not verified:
                result.error = verify_detail
                result.logs = self._safe_logs(compose_file)
                return result
            result.verified = True
        else:
            result.verified = healthy

        result.success = result.verified
        if not result.success:
            result.error = result.error or "Deployment could not be verified"
        return result

    def wait_for_healthy(
        self,
        compose_file: Path,
        timeout: float = 120.0,
        poll_interval: float = 3.0,
    ) -> Tuple[bool, List[Dict[str, Any]], str]:
        deadline = self._clock() + timeout
        last_services: List[Dict[str, Any]] = []
        last_detail = "no services reported"
        while True:
            try:
                last_services = self.client.compose_ps(compose_file)
            except DockerError as exc:
                last_detail = f"compose ps failed: {exc}"
                last_services = []
            else:
                ok, detail = self._evaluate_services(last_services)
                last_detail = detail
                if ok:
                    return (True, last_services, detail)
            if self._clock() >= deadline:
                return (False, last_services, f"Timed out waiting for health: {last_detail}")
            self._sleep(poll_interval)

    @staticmethod
    def _evaluate_services(services: List[Dict[str, Any]]) -> Tuple[bool, str]:
        if not services:
            return (False, "no services reported by compose")
        problems: List[str] = []
        pending: List[str] = []
        for entry in services:
            name = _ps_name(entry)
            state = _ps_state(entry)
            health = _ps_health(entry)
            if state and state not in {"running", "up"}:
                problems.append(f"{name} state={state}")
                continue
            # If a healthcheck exists, require healthy. "starting" means not ready yet.
            if health in {"healthy"}:
                continue
            if health in {"none", ""}:
                # No healthcheck defined; running state is the best available evidence.
                continue
            if health in {"starting"}:
                pending.append(f"{name} health={health}")
                continue
            # unhealthy or any other unexpected status
            problems.append(f"{name} health={health}")
        if problems:
            return (False, "; ".join(problems))
        if pending:
            return (False, "; ".join(pending))
        return (True, f"{len(services)} service(s) running")

    def _verify_endpoints(self, checks: List[Tuple[str, str]]) -> Tuple[bool, str]:
        from ..utils import http_probe

        problems: List[str] = []
        for name, url in checks:
            ok, detail = http_probe(url)
            if not ok:
                problems.append(f"{name}: {detail}")
        if problems:
            return (False, "; ".join(problems))
        return (True, f"{len(checks)} endpoint(s) reachable")

    def _safe_logs(self, compose_file: Path) -> str:
        try:
            return self.client.compose_logs(compose_file, tail=100)
        except DockerError as exc:  # pragma: no cover - defensive
            return f"Unable to collect logs: {exc}"
