"""Layered validation: infrastructure, runtime and application checks.

Every check resolves to exactly one of passed / failed / skipped /
not_applicable. Skipped and not-applicable results are never counted as
successes.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from ..deployment.docker_manager import DockerClient, DockerError, _parse_ps, _ps_health, _ps_name, _ps_state
from ..models import ArchitecturePlan, CheckResult, CheckStatus, ServiceKind
from ..utils import http_probe, load_yaml, read_text_safe, tcp_probe

ENV_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-[^}]*)?\}")


class Validator:
    def __init__(self, client: Optional[DockerClient] = None) -> None:
        self.client = client

    # ------------------------------------------------------------ infrastructure
    def validate_infrastructure(
        self,
        compose_file: Path | str,
        plan: Optional[ArchitecturePlan] = None,
        dockerfiles: Optional[Dict[str, str]] = None,
    ) -> List[CheckResult]:
        compose_file = Path(compose_file)
        results: List[CheckResult] = []

        if not compose_file.exists():
            results.append(
                CheckResult("compose_file_exists", "infrastructure", CheckStatus.FAILED, f"Missing {compose_file}")
            )
            return results
        results.append(CheckResult("compose_file_exists", "infrastructure", CheckStatus.PASSED, str(compose_file)))

        try:
            compose = load_yaml(compose_file)
        except Exception as exc:  # noqa: BLE001 - surface parse errors as failures
            results.append(
                CheckResult("compose_parse", "infrastructure", CheckStatus.FAILED, f"Invalid YAML: {exc}")
            )
            return results

        services = compose.get("services") if isinstance(compose, dict) else None
        if not isinstance(services, dict) or not services:
            results.append(
                CheckResult("compose_services", "infrastructure", CheckStatus.FAILED, "No services defined")
            )
            return results
        results.append(
            CheckResult(
                "compose_services",
                "infrastructure",
                CheckStatus.PASSED,
                f"{len(services)} service(s): {', '.join(sorted(services))}",
            )
        )

        if plan is not None:
            expected = {s.name for s in plan.services}
            missing = sorted(expected - set(services))
            results.append(
                CheckResult(
                    "required_services_present",
                    "infrastructure",
                    CheckStatus.FAILED if missing else CheckStatus.PASSED,
                    f"Missing services: {', '.join(missing)}" if missing else "All planned services present",
                )
            )
            for check_name, planned, actual, label in (
                ("required_networks_present", set(plan.networks), set(compose.get("networks") or {}), "network"),
                ("required_volumes_present", set(plan.volumes), set(compose.get("volumes") or {}), "volume"),
            ):
                missing = sorted(planned - actual)
                results.append(
                    CheckResult(
                        check_name,
                        "infrastructure",
                        CheckStatus.FAILED if missing else CheckStatus.PASSED,
                        f"Missing {label}(s): {', '.join(missing)}" if missing else f"All planned {label}(s) present",
                    )
                )

        results.append(self._validate_env(compose_file, compose))

        if dockerfiles is not None:
            for svc, path in sorted(dockerfiles.items()):
                results.append(self._validate_dockerfile(svc, Path(path)))
        return results

    def _validate_env(self, compose_file: Path, compose: dict) -> CheckResult:
        text = compose_file.read_text(encoding="utf-8")
        # Variables using ${VAR:-default} are optional; only enforce bare vars.
        bare = {
            m.group(1)
            for m in re.finditer(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-[^}]*)?\}", text)
            if ":-" not in m.group(0)
        }
        env_example = compose_file.parent / ".env.example"
        if not bare:
            return CheckResult(
                "environment_configuration",
                "infrastructure",
                CheckStatus.PASSED,
                "No undocumented required environment variables",
            )
        if not env_example.exists():
            return CheckResult(
                "environment_configuration",
                "infrastructure",
                CheckStatus.FAILED,
                f"Missing .env.example; required variables: {', '.join(sorted(bare))}",
            )
        env_text = read_text_safe(env_example) or ""
        documented = {m.group(1) for m in re.finditer(r"^\s*([A-Za-z_][A-Za-z0-9_]*)=", env_text, re.M)}
        missing = sorted(bare - documented)
        return CheckResult(
            "environment_configuration",
            "infrastructure",
            CheckStatus.FAILED if missing else CheckStatus.PASSED,
            f"Undocumented variables: {', '.join(missing)}" if missing else "All required variables documented",
        )

    @staticmethod
    def _validate_dockerfile(service: str, path: Path) -> CheckResult:
        if not path.exists():
            return CheckResult(
                f"dockerfile:{service}", "infrastructure", CheckStatus.FAILED, f"Missing {path}"
            )
        text = read_text_safe(path) or ""
        lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
        problems: List[str] = []
        if not any(ln.upper().startswith("FROM ") for ln in lines):
            problems.append("no FROM instruction")
        if not any(ln.upper().startswith("EXPOSE ") for ln in lines):
            problems.append("no EXPOSE instruction")
        users = [ln.split(None, 1)[1] for ln in lines if ln.upper().startswith("USER ")]
        if not users:
            problems.append("no USER instruction (runs as root)")
        elif any(u.strip().lower() in {"root", "0"} for u in users):
            problems.append("runs as root")
        if not any(ln.upper() == "HEALTHCHECK" or ln.upper().startswith("HEALTHCHECK ") for ln in lines):
            # Health is defined in compose; note it as informational in detail only.
            pass
        return CheckResult(
            f"dockerfile:{service}",
            "infrastructure",
            CheckStatus.FAILED if problems else CheckStatus.PASSED,
            "; ".join(problems) if problems else "FROM/EXPOSE/non-root USER present",
        )

    # ------------------------------------------------------------------ runtime
    def validate_runtime(
        self,
        compose_file: Path | str,
        plan: Optional[ArchitecturePlan] = None,
    ) -> List[CheckResult]:
        compose_file = Path(compose_file)
        results: List[CheckResult] = []
        client = self.client
        if client is None:
            results.append(
                CheckResult("runtime_skipped", "runtime", CheckStatus.SKIPPED, "No Docker client configured")
            )
            return results
        available, reason = client.daemon_reachable()
        if not available:
            results.append(
                CheckResult("docker_daemon", "runtime", CheckStatus.SKIPPED, reason)
            )
            return results
        results.append(CheckResult("docker_daemon", "runtime", CheckStatus.PASSED, reason))

        try:
            ps = client.compose_ps(compose_file)
        except DockerError as exc:
            results.append(
                CheckResult("containers_started", "runtime", CheckStatus.FAILED, str(exc))
            )
            return results

        if not ps:
            results.append(
                CheckResult("containers_started", "runtime", CheckStatus.FAILED, "No containers reported")
            )
            return results

        not_running = [e for e in ps if _ps_state(e) not in {"", "running", "up"}]
        results.append(
            CheckResult(
                "containers_started",
                "runtime",
                CheckStatus.FAILED if not_running else CheckStatus.PASSED,
                f"Not running: {', '.join(_ps_name(e) for e in not_running)}"
                if not_running
                else f"{len(ps)} container(s) running",
            )
        )

        unhealthy = [
            e for e in ps
            if _ps_health(e) not in {"", "none", "healthy", "running"}
        ]
        results.append(
            CheckResult(
                "containers_healthy",
                "runtime",
                CheckStatus.FAILED if unhealthy else CheckStatus.PASSED,
                f"Unhealthy: {', '.join(_ps_name(e) for e in unhealthy)}"
                if unhealthy
                else "All reported containers healthy",
            )
        )

        if plan is not None:
            for svc in plan.services:
                if svc.kind != ServiceKind.APP:
                    continue
                for port in svc.ports:
                    if not port.published:
                        continue
                    ok, detail = tcp_probe("127.0.0.1", port.host_port)
                    results.append(
                        CheckResult(
                            f"port:{svc.name}:{port.host_port}",
                            "runtime",
                            CheckStatus.PASSED if ok else CheckStatus.FAILED,
                            detail,
                        )
                    )

            internal = [s.name for s in plan.services if s.kind != ServiceKind.APP]
            results.append(
                CheckResult(
                    "inter_service_communication",
                    "runtime",
                    CheckStatus.SKIPPED,
                    "Internal service-to-service probes require exec access; not executed automatically."
                    + (f" Internal services: {', '.join(internal)}" if internal else ""),
                )
            )
        return results

    # -------------------------------------------------------------- application
    def validate_application(self, plan: ArchitecturePlan) -> List[CheckResult]:
        results: List[CheckResult] = []
        for svc in plan.services:
            if svc.kind != ServiceKind.APP:
                continue
            for port in svc.ports:
                if not port.published:
                    continue
                url = f"http://127.0.0.1:{port.host_port}/"
                ok, detail = http_probe(url, timeout=5.0)
                results.append(
                    CheckResult(
                        f"http:{svc.name}",
                        "application",
                        CheckStatus.PASSED if ok else CheckStatus.FAILED,
                        f"{url} -> {detail}",
                    )
                )

        for svc in plan.services:
            if svc.kind in {ServiceKind.DATABASE, ServiceKind.CACHE, ServiceKind.BROKER}:
                results.append(
                    CheckResult(
                        f"connectivity:{svc.name}",
                        "application",
                        CheckStatus.NOT_APPLICABLE,
                        f"{svc.name} is internal-only; connectivity is covered by container health checks.",
                    )
                )
        if not results:
            results.append(
                CheckResult(
                    "application_checks",
                    "application",
                    CheckStatus.NOT_APPLICABLE,
                    "No application endpoints were defined.",
                )
            )
        return results

    # ------------------------------------------------------------------- combined
    def run_all(
        self,
        compose_file: Path | str,
        plan: Optional[ArchitecturePlan] = None,
        dockerfiles: Optional[Dict[str, str]] = None,
    ) -> List[CheckResult]:
        results = self.validate_infrastructure(compose_file, plan, dockerfiles)
        results.extend(self.validate_runtime(compose_file, plan))
        if plan is not None:
            results.extend(self.validate_application(plan))
        return results


def summarize(results: Sequence[CheckResult]) -> Dict[str, int]:
    summary = {status.value: 0 for status in CheckStatus}
    for result in results:
        summary[result.status.value] += 1
    summary["total"] = len(results)
    return summary
