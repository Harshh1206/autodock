"""Layered validation: infrastructure, runtime and application checks.

Every check resolves to exactly one of passed / failed / skipped /
not_applicable. Skipped and not-applicable results are never counted as
successes.
"""

from __future__ import annotations

import json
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
        # Semantic coherence checks (command/port/healthcheck/env/db/build context)
        if plan is not None:
            results.extend(self._validate_plan_coherence(plan, compose, dockerfiles or {}))
            results.extend(self._validate_env_and_data_risks(plan, compose_file, dockerfiles or {}))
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
        # Node ownership risk: copies as root then USER app without chown.
        if "USER " in text.upper() and "COPY --FROM=" in text.upper() and "--chown=" not in text.lower():
            # Python template uses chown -R; node template should too.
            if "chown" not in text.lower():
                problems.append("copies files as root but no chown before non-root USER (permission risk)")
        return CheckResult(
            f"dockerfile:{service}",
            "infrastructure",
            CheckStatus.FAILED if problems else CheckStatus.PASSED,
            "; ".join(problems) if problems else "FROM/EXPOSE/non-root USER present",
        )

    def _validate_plan_coherence(self, plan: ArchitecturePlan, compose: dict, dockerfiles: Dict[str, str]) -> List[CheckResult]:
        results: List[CheckResult] = []
        services = compose.get("services") if isinstance(compose, dict) else {}
        for svc in plan.services:
            if svc.kind != ServiceKind.APP:
                continue
            cmd = (svc.command or "").strip()
            build_context = (self._project_root_hint(dockerfiles.get(svc.name)) if dockerfiles.get(svc.name) else None)
            # command/script existence
            if not cmd:
                results.append(CheckResult(f"command:{svc.name}", "infrastructure", CheckStatus.FAILED,
                    "No start command was generated; set an explicit command."))
            else:
                issue = self._command_issue(svc, cmd, dockerfiles.get(svc.name))
                if issue:
                    results.append(CheckResult(f"command:{svc.name}", "infrastructure", CheckStatus.FAILED, issue))
                else:
                    results.append(CheckResult(f"command:{svc.name}", "infrastructure", CheckStatus.PASSED, f"Command: {cmd}"))

            # port coherence
            compose_svc = services.get(svc.name, {}) if isinstance(services, dict) else {}
            compose_cmd = compose_svc.get("command")
            ports = svc.ports or []
            if ports:
                declared = ports[0].container_port
                dockerfile_path = dockerfiles.get(svc.name)
                df_text = read_text_safe(Path(dockerfile_path)) if dockerfile_path else None
                expose_match = re.search(r"(?im)^EXPOSE\s+(\d+)", df_text or "")
                exposed = int(expose_match.group(1)) if expose_match else None
                if exposed and exposed != declared:
                    results.append(CheckResult(f"port_coherence:{svc.name}", "infrastructure", CheckStatus.FAILED,
                        f"Dockerfile EXPOSE {exposed} != planned container port {declared}"))
                else:
                    results.append(CheckResult(f"port_coherence:{svc.name}", "infrastructure", CheckStatus.PASSED,
                        f"Container port {declared} is coherent"))

                # healthcheck port
                hc = svc.healthcheck.test if svc.healthcheck else []
                hc_text = " ".join(hc)
                m = re.search(r"localhost:(\d+)", hc_text)
                if m and int(m.group(1)) != declared:
                    results.append(CheckResult(f"healthcheck_port:{svc.name}", "infrastructure", CheckStatus.FAILED,
                        f"Healthcheck targets port {m.group(1)} but service port is {declared}"))
                elif m:
                    results.append(CheckResult(f"healthcheck_port:{svc.name}", "infrastructure", CheckStatus.PASSED,
                        f"Healthcheck targets port {declared}"))
        return results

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

    def _validate_env_and_data_risks(self, plan: ArchitecturePlan, compose_file: Path, dockerfiles: Dict[str, str]) -> List[CheckResult]:
        results: List[CheckResult] = []
        # Required env keys from .env.example files (names only).
        for svc in plan.services:
            if svc.kind != ServiceKind.APP:
                continue
            ctx = self._project_root_hint(dockerfiles.get(svc.name))
            if not ctx:
                continue
            env_example = None
            for name in (".env.example", ".env.sample", ".env.template", ".env.dist"):
                p = ctx / name
                if p.exists():
                    env_example = p
                    break
            if env_example:
                keys = []
                for line in (read_text_safe(env_example) or "").splitlines():
                    line=line.strip()
                    if not line or line.startswith('#') or '=' not in line: continue
                    k=line.split('=',1)[0].strip()
                    if re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', k): keys.append(k)
                missing = [k for k in keys if k not in (svc.environment or {})]
                if missing:
                    results.append(CheckResult(f"env:{svc.name}", "infrastructure", CheckStatus.FAILED,
                        f"Required env vars not configured in compose: {', '.join(missing[:8])}" + ("..." if len(missing)>8 else "")))
                else:
                    results.append(CheckResult(f"env:{svc.name}", "infrastructure", CheckStatus.PASSED, "Required env vars are documented/configured"))
            # Build context/dockerfile existence
            if dockerfiles.get(svc.name):
                df = Path(dockerfiles[svc.name])
                if not df.exists():
                    results.append(CheckResult(f"build_context:{svc.name}", "infrastructure", CheckStatus.FAILED, f"Dockerfile missing: {df}"))
                else:
                    results.append(CheckResult(f"build_context:{svc.name}", "infrastructure", CheckStatus.PASSED, "Build context/Dockerfile exist"))
            # DB file baked into image risk
            ignore = ctx / ".dockerignore"
            if ignore.exists():
                ign = read_text_safe(ignore) or ""
                has_db_ignore = any(pat in ign for pat in ("*.db", "*.sqlite", "*.sqlite3"))
            else:
                has_db_ignore = False
            db_files = [p.name for p in ctx.glob('*.db')] + [p.name for p in ctx.glob('*.sqlite*')]
            if db_files and not has_db_ignore:
                results.append(CheckResult(f"db_artifacts:{svc.name}", "infrastructure", CheckStatus.FAILED,
                    f"Database files present but not excluded by .dockerignore: {', '.join(db_files[:5])}"))
            elif db_files:
                results.append(CheckResult(f"db_artifacts:{svc.name}", "infrastructure", CheckStatus.PASSED,
                    "Database files are excluded from build context"))
        return results

    @staticmethod
    def _project_root_hint(dockerfile_path: Optional[str]) -> Optional[Path]:
        if not dockerfile_path:
            return None
        p = Path(dockerfile_path)
        return p.parent if p.exists() else None

    @staticmethod
    def _command_issue(svc, cmd: str, dockerfile_path: Optional[str]) -> Optional[str]:
        # Detect obviously broken Node commands.
        if cmd == "npm start" or cmd.startswith("npm run start"):
            ctx = Validator._project_root_hint(dockerfile_path)
            if ctx:
                pkg = ctx / "package.json"
                pkg_text = read_text_safe(pkg)
                if pkg_text:
                    try:
                        data = json.loads(pkg_text)
                        scripts = data.get("scripts") or {}
                        if "start" not in scripts:
                            return "Command uses 'npm start' but package.json has no start script."
                    except Exception:
                        pass
            # if no package.json found, be conservative only when entry is missing
            if not svc.entry_point:
                return "Command uses 'npm start' but no entry point/start script evidence was found."
        if cmd.startswith("node "):
            entry = cmd.split(None, 1)[1].strip()
            ctx = Validator._project_root_hint(dockerfile_path)
            if ctx and entry and not (ctx / entry).exists():
                return f"Command references missing entry point: {entry}"
        if cmd.startswith("python "):
            entry = cmd.split(None, 1)[1].strip()
            ctx = Validator._project_root_hint(dockerfile_path)
            if ctx and entry and "/" not in entry and not (ctx / entry).exists():
                # allow module-style? only flag obvious file case
                if entry.endswith('.py'):
                    return f"Command references missing Python entry point: {entry}"
        return None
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
