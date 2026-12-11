"""AutoDOCK command-line interface.

Commands mirror the workflow phases: scan, plan, generate, validate, deploy,
test, status, stop, monitor, report and the all-in-one ``run``.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .approval import ApprovalDenied, ApprovalManager
from .architecture.planner import ArchitecturePlanner
from .deployment.docker_manager import DeploymentEngine, DockerClient
from .generator.infrastructure_generator import (
    GenerationResult,
    InfrastructureExistsError,
    InfrastructureGenerator,
)
from .models import (
    ArchitecturePlan,
    CheckResult,
    CheckStatus,
    RepositoryInventory,
    Severity,
    to_dict,
)
from .monitoring.monitor import Monitor, MonitorConfig
from .reporting.report_generator import ReportGenerator
from .scanner.repository_scanner import RepositoryScanner
from .security.analyzer import SecurityAnalyzer
from .testing.validator import Validator, summarize
from .utils import dedupe, ensure_dir, write_json

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_APPROVAL = 2
EXIT_DOCKER = 3


# --------------------------------------------------------------------------- helpers
def _out_dir(project: Path, out: Optional[str]) -> Path:
    return Path(out).expanduser().resolve() if out else (project / "autodock-out")


def _artifact_paths(out: Path) -> Dict[str, Path]:
    return {
        "inventory": out / "autodock-inventory.json",
        "plan": out / "architecture-plan.json",
        "generation": out / "generated-files.json",
        "validation": out / "validation.json",
        "deployment": out / "deployment-result.json",
        "tests": out / "test-results.json",
        "security": out / "security-findings.json",
        "compose": out / "docker-compose.yml",
        "env": out / ".env.example",
        "approvals": out / "approvals.json",
    }


def _scan(project: Path) -> RepositoryInventory:
    return RepositoryScanner().scan(project)


def _ensure_inventory(project: Path, out: Path) -> RepositoryInventory:
    path = _artifact_paths(out)["inventory"]
    inventory = _scan(project)
    ensure_dir(out)
    write_json(path, inventory.to_dict())
    return inventory


def _ensure_plan(project: Path, out: Path) -> Tuple[RepositoryInventory, ArchitecturePlan]:
    inventory = _ensure_inventory(project, out)
    plan = ArchitecturePlanner().plan(inventory)
    write_json(_artifact_paths(out)["plan"], plan.to_dict())
    return inventory, plan


def _dockerfile_map(project: Path, plan: ArchitecturePlan) -> Dict[str, str]:
    mapping: Dict[str, str] = {}
    for svc in plan.services:
        if svc.kind.value != "app":
            continue
        context = (project / (svc.build_context or ".")).resolve()
        generated = context / f"Dockerfile.autodock.{svc.name}"
        declared = context / (svc.dockerfile or "Dockerfile")
        mapping[svc.name] = str(generated if generated.exists() else declared)
    return mapping


def _approval(args: argparse.Namespace) -> ApprovalManager:
    return ApprovalManager(
        auto_approve_risky=getattr(args, "approve_risky", False),
        interactive=False if getattr(args, "non_interactive", False) else None,
    )


def _print_checks(results: List[CheckResult]) -> None:
    for result in results:
        print(f"[{result.status.value.upper():>14}] {result.layer:<13} {result.name}: {result.detail}")


def _persist_checks(out: Path, results: List[CheckResult]) -> Path:
    ensure_dir(out)
    path = _artifact_paths(out)["tests"]
    write_json(
        path,
        {
            "summary": summarize(results),
            "results": [r.to_dict() for r in results],
        },
    )
    return path


def _persist_security(out: Path, findings: List) -> Path:
    ensure_dir(out)
    path = _artifact_paths(out)["security"]
    write_json(path, {"findings": [f.to_dict() for f in findings], "count": len(findings)})
    return path


def _persist_validation(out: Path, results: List[CheckResult]) -> Path:
    ensure_dir(out)
    path = _artifact_paths(out)["validation"]
    write_json(
        path,
        {
            "summary": summarize(results),
            "results": [r.to_dict() for r in results],
        },
    )
    return path


def _validate_infrastructure(
    project: Path,
    out: Path,
    plan: ArchitecturePlan,
    compose: Path,
    client: Optional[DockerClient] = None,
) -> List[CheckResult]:
    """Read-only validation of generated infrastructure (no approvals, no deploy)."""
    validator = Validator(client=client)
    results = validator.validate_infrastructure(compose, plan, _dockerfile_map(project, plan))

    # `docker compose config` is a strong static check but needs the Compose CLI,
    # not a running daemon. Skip cleanly when the client cannot provide it.
    config_checker = getattr(client, "compose_config_validate", None)
    if config_checker is not None:
        try:
            config_result = config_checker(compose)
            ok = bool(getattr(config_result, "ok", False))
            results.append(
                CheckResult(
                    "compose_config",
                    "infrastructure",
                    CheckStatus.PASSED if ok else CheckStatus.FAILED,
                    "docker compose config accepted the file"
                    if ok
                    else "docker compose config rejected the file",
                )
            )
        except Exception as exc:  # noqa: BLE001 - Compose CLI may be unavailable
            results.append(
                CheckResult(
                    "compose_config",
                    "infrastructure",
                    CheckStatus.SKIPPED,
                    f"docker compose config unavailable: {exc}",
                )
            )

    deployment = out / "deployment-result.json"
    if not deployment.exists():
        results.append(
            CheckResult(
                "deployment_artifact",
                "infrastructure",
                CheckStatus.NOT_APPLICABLE,
                "No deployment has been recorded yet.",
            )
        )
    return results


def _security_findings(project: Path, out: Path, plan: ArchitecturePlan) -> List:
    compose = _artifact_paths(out)["compose"]
    analyzer = SecurityAnalyzer()
    return analyzer.analyze(
        compose_file=compose if compose.exists() else None,
        dockerfiles=_dockerfile_map(project, plan),
        plan=plan,
        env_example=_artifact_paths(out)["env"],
    )


def _container_health(client: DockerClient, compose: Path) -> List[Dict[str, Any]]:
    from .deployment.docker_manager import _ps_health, _ps_name, _ps_state

    try:
        rows = client.compose_ps(compose)
    except Exception:  # noqa: BLE001 - reporting best effort
        return []
    return [
        {
            "name": _ps_name(row),
            "state": _ps_state(row) or "unknown",
            "health": _ps_health(row) or "none",
            "restart_count": int(row.get("RestartCount", 0) or 0),
        }
        for row in rows
    ]


def _load_inventory_or_scan(project: Path, out: Path) -> RepositoryInventory:
    path = _artifact_paths(out)["inventory"]
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            # minimal reconstruction; fall back to scan on mismatch
            inv = RepositoryInventory(root=data.get("root", str(project)), project_name=data.get("project_name", project.name))
            for k, v in data.items():
                if hasattr(inv, k):
                    setattr(inv, k, v)
            return inv
        except Exception:
            pass
    return _ensure_inventory(project, out)


def _load_approvals(out: Path) -> List[Dict[str, Any]]:
    path = _artifact_paths(out)["approvals"]
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return list(data.get("records") or [])
            if isinstance(data, list):
                return data
        except Exception:
            return []
    return []


def _regenerate_report(project: Path, out: Path, inventory: RepositoryInventory, plan: ArchitecturePlan,
                       deployment: Optional[Dict[str, Any]], checks: List[CheckResult], findings: List,
                       approvals: List[Dict[str, Any]], failed: List[str]) -> None:
    if not findings:
        findings = _security_findings(project, out, plan)
        _persist_security(out, findings)
    context = _build_report_context(project, out, plan, inventory, deployment, checks, findings, approvals, failed)
    ReportGenerator().generate(context, out, plan.project_name)


def _build_report_context(
    project: Path,
    out: Path,
    plan: ArchitecturePlan,
    inventory: RepositoryInventory,
    deployment: Optional[Dict[str, Any]],
    checks: List[CheckResult],
    findings: List,
    approvals: List[Dict[str, Any]],
    failed: List[str],
) -> Dict[str, Any]:
    paths = _artifact_paths(out)
    infrastructure: Dict[str, Any] = {}
    if paths["generation"].exists():
        try:
            infrastructure = json.loads(paths["generation"].read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            infrastructure = {}
    app_health = [
        {"name": r.name, "status": r.status.value, "detail": r.detail}
        for r in checks
        if r.layer == "application"
    ]
    client = DockerClient()
    container_health = _container_health(client, paths["compose"]) if paths["compose"].exists() else []

    deployment = deployment or {}
    unresolved = dedupe(list(plan.risks) + list(inventory.uncertainties))
    return {
        "repository": inventory.to_dict(),
        "architecture": plan.to_dict(),
        "infrastructure": infrastructure,
        "deployment": deployment,
        "container_health": container_health,
        "application_health": app_health,
        "tests": {"summary": summarize(checks), "results": [c.to_dict() for c in checks]},
        "security": {"findings": [f.to_dict() for f in findings]},
        "approvals": approvals,
        "failed_operations": failed,
        "unresolved": unresolved,
    }


# --------------------------------------------------------------------------- commands
def cmd_scan(args: argparse.Namespace) -> int:
    project = Path(args.project).expanduser().resolve()
    out = _out_dir(project, args.out)
    try:
        inventory = _ensure_inventory(project, out)
    except (FileNotFoundError, NotADirectoryError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    if args.json:
        print(json.dumps(inventory.to_dict(), indent=2))
        print(f"Inventory written to {_artifact_paths(out)['inventory']}", file=sys.stderr)
        return EXIT_OK
    else:
        print(f"Repository: {inventory.root}")
        print(f"Project:    {inventory.project_name}")
        print(f"Files:      {inventory.files_scanned}")
        print(f"Languages:  {inventory.languages or 'none detected'}")
        print(f"Frameworks: {inventory.frameworks or 'none detected'}")
        print(f"Services:   {[s.name for s in inventory.services] or 'none detected'}")
        print(f"Existing infrastructure: {inventory.has_existing_infrastructure}")
        if inventory.uncertainties:
            print("Uncertainties:")
            for item in inventory.uncertainties:
                print(f"  - {item}")
    print(f"Inventory written to {_artifact_paths(out)['inventory']}")
    return EXIT_OK


def cmd_plan(args: argparse.Namespace) -> int:
    project = Path(args.project).expanduser().resolve()
    out = _out_dir(project, args.out)
    try:
        inventory, plan = _ensure_plan(project, out)
    except (FileNotFoundError, NotADirectoryError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    if args.json:
        print(json.dumps(plan.to_dict(), indent=2))
        print(f"Plan written to {_artifact_paths(out)['plan']}", file=sys.stderr)
        return EXIT_OK
    else:
        print(f"Architecture plan for {plan.project_name}")
        for svc in plan.services:
            ports = ", ".join(
                f"{p.host_port}:{p.container_port}" if p.published else f"{p.container_port} internal"
                for p in svc.ports
            )
            print(f"  - {svc.name} [{svc.kind.value}] image={svc.image} ports={ports or 'none'}")
            print(f"      {svc.responsibility}")
        print("Risks:")
        for risk in plan.risks:
            print(f"  - {risk}")
    print(f"Plan written to {_artifact_paths(out)['plan']}")
    return EXIT_OK


def _generate(project: Path, out: Path, plan: ArchitecturePlan, approval: ApprovalManager) -> GenerationResult:
    generator = InfrastructureGenerator()
    try:
        return generator.generate(plan, project, out)
    except InfrastructureExistsError as exc:
        print("The following files already exist and would be overwritten:")
        for path in exc.conflicts:
            print(f"  - {path}")
        approval.require(
            "overwrite_infrastructure",
            "Overwrite existing generated Docker infrastructure.",
            "Existing Dockerfile.autodock.*, compose and env example files will be replaced.",
        )
        return generator.generate(plan, project, out, overwrite_approved=True)


def cmd_generate(args: argparse.Namespace) -> int:
    project = Path(args.project).expanduser().resolve()
    out = _out_dir(project, args.out)
    try:
        _, plan = _ensure_plan(project, out)
        result = _generate(project, out, plan, _approval(args))
    except ApprovalDenied as exc:
        print(f"approval denied: {exc}", file=sys.stderr)
        return EXIT_APPROVAL
    except (FileNotFoundError, NotADirectoryError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    write_json(_artifact_paths(out)["plan"], plan.to_dict())
    print(f"Generated {len(result.files)} file(s):")
    for item in result.files:
        print(f"  - {item.path} ({item.kind})")
    for warning in result.warnings:
        print(f"warning: {warning}")
    print(f"Compose file: {result.compose_file}")
    print(f"Environment example: {result.env_example}")
    return EXIT_OK


def _load_plan(out: Path) -> Optional[ArchitecturePlan]:
    path = _artifact_paths(out)["plan"]
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        # Rehydrate minimal plan for validation/deploy; keep raw services.
        from .models import ServicePlan, PortMapping, HealthCheckSpec, ServiceKind
        services = []
        for s in data.get("services", []):
            ports = [PortMapping(container_port=p["container_port"], host_port=p.get("host_port"), protocol=p.get("protocol","tcp")) for p in s.get("ports",[])]
            hc = s.get("healthcheck")
            healthcheck = HealthCheckSpec(test=hc["test"], interval=hc.get("interval","30s"), timeout=hc.get("timeout","5s"), retries=hc.get("retries",5), start_period=hc.get("start_period","20s")) if hc else None
            services.append(ServicePlan(
                name=s["name"], kind=ServiceKind(s.get("kind","app")), responsibility=s.get("responsibility",""),
                image=s.get("image",""), language=s.get("language"), framework=s.get("framework"),
                build_context=s.get("build_context"), dockerfile=s.get("dockerfile"), ports=ports,
                volumes=s.get("volumes",[]), environment=s.get("environment",{}), healthcheck=healthcheck,
                depends_on=s.get("depends_on",[]), command=s.get("command"), restart=s.get("restart","unless-stopped"),
                user=s.get("user"), networks=s.get("networks",[]), resource_limits=s.get("resource_limits",{}),
            ))
        return ArchitecturePlan(project_name=data.get("project_name","project"), services=services,
                                networks=data.get("networks",{}), volumes=data.get("volumes",{}),
                                risks=data.get("risks",[]), notes=data.get("notes",[]),
                                source_inventory=data.get("source_inventory"))
    except Exception:
        return None


def _load_or_plan(project: Path, out: Path) -> Tuple[RepositoryInventory, ArchitecturePlan]:
    plan = _load_plan(out)
    if plan is not None:
        return _load_inventory_or_scan(project, out), plan
    return _ensure_plan(project, out)


def cmd_validate(args: argparse.Namespace) -> int:
    """Validate generated infrastructure without building or deploying anything."""
    project = Path(args.project).expanduser().resolve()
    out = _out_dir(project, args.out)
    try:
        _, plan = _load_or_plan(project, out)
    except (FileNotFoundError, NotADirectoryError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    compose = Path(args.compose).expanduser().resolve() if args.compose else _artifact_paths(out)["compose"]
    if not compose.exists():
        print(f"error: compose file not found: {compose}. Run `autodock generate` first.", file=sys.stderr)
        return EXIT_FAILURE
    results = _validate_infrastructure(project, out, plan, compose, DockerClient())
    _print_checks(results)
    summary = summarize(results)
    path = _persist_validation(out, results)
    print("Summary: " + ", ".join(f"{k}={v}" for k, v in summary.items() if k != "total"))
    print(f"Validation written to {path}")
    return EXIT_FAILURE if summary.get(CheckStatus.FAILED.value, 0) else EXIT_OK


def _load_checks(out: Path) -> List[CheckResult]:
    path = _artifact_paths(out)["tests"]
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return [
            CheckResult(name=r["name"], layer=r["layer"], status=CheckStatus(r["status"]), detail=r.get("detail", ""))
            for r in raw.get("results", [])
        ]
    except Exception:
        return []


def _deploy(
    project: Path,
    out: Path,
    plan: ArchitecturePlan,
    compose: Path,
    approval: ApprovalManager,
) -> Tuple[int, Dict[str, Any]]:
    approval.require(
        "deploy",
        f"Build images and start containers from {compose.name}.",
        "Containers will be built/started and published application ports will listen on the host. "
        "Existing containers from the same compose project may be recreated.",
    )
    ensure_dir(out)
    write_json(_artifact_paths(out)["approvals"], {"records": approval.summary()})
    client = DockerClient()
    available, reason = client.daemon_reachable()
    if not available:
        print(f"error: Docker daemon unavailable: {reason}", file=sys.stderr)
        payload = {"success": False, "verified": False, "error": reason, "steps": []}
        write_json(_artifact_paths(out)["deployment"], payload)
        _regenerate_report(project, out, _load_inventory_or_scan(project, out), plan, payload, _load_checks(out), _security_findings(project, out, plan), approval.summary(), [reason])
        return EXIT_DOCKER, payload

    from .architecture.planner import ArchitecturePlanner

    engine = DeploymentEngine(client)
    result = engine.deploy(compose, endpoint_checks=ArchitecturePlanner.endpoint_checks(plan))
    payload = result.to_dict()
    write_json(_artifact_paths(out)["deployment"], payload)
    try:
        _regenerate_report(project, out, _load_inventory_or_scan(project, out), plan, payload, _load_checks(out), _security_findings(project, out, plan), approval.summary(), [str(payload.get("error"))] if payload.get("error") else [])
    except Exception:
        pass
    if result.success:
        print("Deployment succeeded and was verified.")
        return EXIT_OK, payload
    print(f"Deployment failed: {result.error}", file=sys.stderr)
    if result.logs:
        print("--- recent logs ---", file=sys.stderr)
        print(result.logs, file=sys.stderr)
    return EXIT_FAILURE, payload


def cmd_deploy(args: argparse.Namespace) -> int:
    project = Path(args.project).expanduser().resolve()
    out = _out_dir(project, args.out)
    try:
        _, plan = _load_or_plan(project, out)
    except (FileNotFoundError, NotADirectoryError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    compose = Path(args.compose).expanduser().resolve() if args.compose else _artifact_paths(out)["compose"]
    if not compose.exists():
        print(f"error: compose file not found: {compose}. Run `autodock generate` first.", file=sys.stderr)
        return EXIT_FAILURE
    try:
        code, _ = _deploy(project, out, plan, compose, _approval(args))
        return code
    except ApprovalDenied as exc:
        print(f"approval denied: {exc}", file=sys.stderr)
        return EXIT_APPROVAL


def cmd_test(args: argparse.Namespace) -> int:
    project = Path(args.project).expanduser().resolve()
    out = _out_dir(project, args.out)
    try:
        _, plan = _load_or_plan(project, out)
    except (FileNotFoundError, NotADirectoryError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    compose = Path(args.compose).expanduser().resolve() if args.compose else _artifact_paths(out)["compose"]
    client = DockerClient()
    validator = Validator(client=client)
    results = validator.validate_infrastructure(compose, plan, _dockerfile_map(project, plan))
    results.extend(validator.validate_runtime(compose, plan))
    if client.is_available():
        results.extend(validator.validate_application(plan))
    else:
        results.append(
            CheckResult(
                "application_checks",
                "application",
                CheckStatus.SKIPPED,
                "Docker daemon unavailable; application endpoints were not probed.",
            )
        )
    _print_checks(results)
    summary = summarize(results)
    _persist_checks(out, results)
    print("Summary: " + ", ".join(f"{k}={v}" for k, v in summary.items() if k != "total"))
    return EXIT_FAILURE if summary.get(CheckStatus.FAILED.value, 0) else EXIT_OK


def cmd_status(args: argparse.Namespace) -> int:
    """Report runtime container status. Read-only; never requires approval."""
    project = Path(args.project).expanduser().resolve()
    out = _out_dir(project, args.out)
    compose = Path(args.compose).expanduser().resolve() if args.compose else _artifact_paths(out)["compose"]
    if not compose.exists():
        print(f"error: compose file not found: {compose}. Run `autodock generate` first.", file=sys.stderr)
        return EXIT_FAILURE

    from .deployment.docker_manager import _ps_health, _ps_name, _ps_state

    client = DockerClient()
    available, reason = client.daemon_reachable()
    if not available:
        print(f"error: Docker daemon unavailable: {reason}", file=sys.stderr)
        return EXIT_DOCKER
    try:
        rows = client.compose_ps(compose)
    except Exception as exc:  # noqa: BLE001 - surface status errors to the agent
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FAILURE

    services = [
        {
            "name": _ps_name(row),
            "state": _ps_state(row) or "unknown",
            "health": _ps_health(row) or "none",
            "restart_count": int(row.get("RestartCount", 0) or 0),
        }
        for row in rows
    ]
    if args.json:
        print(json.dumps({"compose_file": str(compose), "services": services}, indent=2))
    else:
        if not services:
            print("No containers reported by compose.")
        else:
            print(f"{'SERVICE':<28} {'STATE':<12} {'HEALTH':<12} RESTARTS")
            for svc in services:
                print(
                    f"{svc['name']:<28} {svc['state']:<12} {svc['health']:<12} {svc['restart_count']}"
                )
        print(f"Compose file: {compose}")
    return EXIT_OK


def cmd_stop(args: argparse.Namespace) -> int:
    """Safely stop services (compose down, volumes preserved). Requires approval."""
    project = Path(args.project).expanduser().resolve()
    out = _out_dir(project, args.out)
    compose = Path(args.compose).expanduser().resolve() if args.compose else _artifact_paths(out)["compose"]
    if not compose.exists():
        print(f"error: compose file not found: {compose}. Run `autodock generate` first.", file=sys.stderr)
        return EXIT_FAILURE

    approval = _approval(args)
    try:
        approval.require(
            "remove_containers",
            f"Stop and remove containers defined by {compose.name}.",
            "Containers and the project network are removed. Named volumes are PRESERVED; "
            "no persistent data is deleted.",
        )
    except ApprovalDenied as exc:
        print(f"approval denied: {exc}", file=sys.stderr)
        return EXIT_APPROVAL

    client = DockerClient()
    available, reason = client.daemon_reachable()
    if not available:
        print(f"error: Docker daemon unavailable: {reason}", file=sys.stderr)
        return EXIT_DOCKER
    try:
        result = client.compose_down(compose, remove_volumes=False, remove_orphans=True)
    except Exception as exc:  # noqa: BLE001 - surface stop errors to the agent
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    if not getattr(result, "ok", False):
        print(f"error: stop failed: {getattr(result, 'output', '')}".rstrip(), file=sys.stderr)
        return EXIT_FAILURE
    print("Services stopped. Named volumes were preserved (no data deleted).")
    return EXIT_OK


def cmd_monitor(args: argparse.Namespace) -> int:
    project = Path(args.project).expanduser().resolve()
    out = _out_dir(project, args.out)
    try:
        _, plan = _load_or_plan(project, out)
    except (FileNotFoundError, NotADirectoryError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    compose = Path(args.compose).expanduser().resolve() if args.compose else _artifact_paths(out)["compose"]
    if not compose.exists():
        print(f"error: compose file not found: {compose}. Run `autodock generate` first.", file=sys.stderr)
        return EXIT_FAILURE

    from .architecture.planner import ArchitecturePlanner

    config = MonitorConfig(
        compose_file=str(compose),
        interval=args.interval,
        max_restarts=args.max_restarts,
        cooldown=args.cooldown,
        endpoints=ArchitecturePlanner.endpoint_checks(plan),
        state_file=str(out / "autodock-monitor-state.json"),
        log_file=str(out / "autodock-monitor.log"),
        iterations=1 if args.once else args.iterations,
        echo=not args.quiet,
    )
    monitor = Monitor(config, DockerClient())
    history = monitor.run()
    print(f"Monitor wrote {len(history)} snapshot(s) to {config.state_file}")
    if history and not history[-1].get("docker_available"):
        return EXIT_DOCKER
    return EXIT_OK


def cmd_report(args: argparse.Namespace) -> int:
    project = Path(args.project).expanduser().resolve()
    out = _out_dir(project, args.out)
    try:
        inventory, plan = _load_or_plan(project, out)
    except (FileNotFoundError, NotADirectoryError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FAILURE

    paths = _artifact_paths(out)
    deployment: Optional[Dict[str, Any]] = None
    if paths["deployment"].exists():
        try:
            deployment = json.loads(paths["deployment"].read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            deployment = None
    checks: List[CheckResult] = []
    if paths["tests"].exists():
        try:
            raw = json.loads(paths["tests"].read_text(encoding="utf-8"))
            checks = [
                CheckResult(
                    name=r["name"],
                    layer=r["layer"],
                    status=CheckStatus(r["status"]),
                    detail=r.get("detail", ""),
                )
                for r in raw.get("results", [])
            ]
        except (json.JSONDecodeError, KeyError, ValueError):
            checks = []
    findings = _security_findings(project, out, plan)
    _persist_security(out, findings)
    failed: List[str] = []
    if deployment and deployment.get("error"):
        failed.append(str(deployment["error"]))

    context = _build_report_context(project, out, plan, inventory, deployment, checks, findings, [], failed)
    paths_out = ReportGenerator().generate(context, out, plan.project_name)
    print(f"Markdown report: {paths_out['markdown']}")
    print(f"JSON report:     {paths_out['json']}")
    return EXIT_OK


def cmd_run(args: argparse.Namespace) -> int:
    project = Path(args.project).expanduser().resolve()
    out = _out_dir(project, args.out)
    approval = _approval(args)
    failed: List[str] = []
    deployment: Optional[Dict[str, Any]] = None
    checks: List[CheckResult] = []
    findings: List = []

    try:
        # Full run may rescan, but preserve an existing approved plan only if user asked? 
        # Default: scan+plan to keep artifacts coherent.
        inventory, plan = _ensure_plan(project, out)
    except (FileNotFoundError, NotADirectoryError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    print(f"Scanned {inventory.files_scanned} files; planned {len(plan.services)} service(s).")

    try:
        generation = _generate(project, out, plan, approval)
        write_json(_artifact_paths(out)["plan"], plan.to_dict())
        print(f"Generated {len(generation.files)} infrastructure file(s).")
    except ApprovalDenied as exc:
        failed.append(f"generation approval denied: {exc}")
        print(f"approval denied: {exc}", file=sys.stderr)
        _write_run_report(project, out, plan, inventory, deployment, checks, findings, approval, failed)
        return EXIT_APPROVAL

    compose = _artifact_paths(out)["compose"]
    exit_code = EXIT_OK

    # Step 7: validate the generated configuration before deploying.
    validation = _validate_infrastructure(project, out, plan, compose, DockerClient())
    _persist_validation(out, validation)
    if any(r.status == CheckStatus.FAILED for r in validation):
        print("warning: generated configuration failed validation; see validation.json.")

    # Deploy only if approved; never assume approval from generation.
    try:
        code, deployment = _deploy(project, out, plan, compose, approval)
        if code != EXIT_OK:
            exit_code = code
            if code == EXIT_DOCKER:
                failed.append("deployment skipped: Docker daemon unavailable")
            else:
                failed.append("deployment failed")
    except ApprovalDenied as exc:
        failed.append(f"deployment approval denied: {exc}")
        print(f"deployment approval denied: {exc}", file=sys.stderr)
        exit_code = EXIT_APPROVAL

    client = DockerClient()
    validator = Validator(client=client)
    checks = validator.validate_infrastructure(compose, plan, _dockerfile_map(project, plan))
    checks.extend(validator.validate_runtime(compose, plan))
    if client.is_available():
        checks.extend(validator.validate_application(plan))
    else:
        checks.append(
            CheckResult(
                "application_checks",
                "application",
                CheckStatus.SKIPPED,
                "Docker daemon unavailable; application endpoints were not probed.",
            )
        )
    _persist_checks(out, checks)

    findings = _security_findings(project, out, plan)
    _persist_security(out, findings)
    critical = [f for f in findings if f.severity in {Severity.CRITICAL, Severity.HIGH}]
    if critical and exit_code == EXIT_OK:
        print(f"warning: {len(critical)} high/critical security finding(s); see report.")

    _write_run_report(project, out, plan, inventory, deployment, checks, findings, approval, failed)
    _print_checks(checks)
    return exit_code


def _write_run_report(
    project: Path,
    out: Path,
    plan: ArchitecturePlan,
    inventory: RepositoryInventory,
    deployment: Optional[Dict[str, Any]],
    checks: List[CheckResult],
    findings: List,
    approval: ApprovalManager,
    failed: List[str],
) -> None:
    context = _build_report_context(
        project, out, plan, inventory, deployment, checks, findings, approval.summary(), failed
    )
    paths = ReportGenerator().generate(context, out, plan.project_name)
    print(f"Report: {paths['markdown']}")


# --------------------------------------------------------------------------- parser
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="autodock",
        description="AutoDOCK — autonomous container infrastructure engineering for AI agents.",
    )
    parser.add_argument("--version", action="version", version="autodock 1.0.0")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_common(p: argparse.ArgumentParser) -> None:
        p.add_argument("project", nargs="?", default=".", help="Target repository path (default: .)")
        p.add_argument("--out", help="Output directory (default: <project>/autodock-out)")
        p.add_argument("--compose", help="Explicit compose file for deploy/test/monitor")
        p.add_argument("--json", action="store_true", help="Print machine-readable JSON")
        p.add_argument("--approve-risky", action="store_true", help="Approve risky actions non-interactively")
        p.add_argument("--non-interactive", action="store_true", help="Never prompt; deny risky actions unless --approve-risky")

    p_scan = sub.add_parser("scan", help="Scan a repository and write an architecture inventory")
    add_common(p_scan)
    p_scan.set_defaults(func=cmd_scan)

    p_plan = sub.add_parser("plan", help="Produce an architecture plan from the inventory")
    add_common(p_plan)
    p_plan.set_defaults(func=cmd_plan)

    p_gen = sub.add_parser("generate", help="Generate Dockerfiles, compose, env example and health script")
    add_common(p_gen)
    p_gen.set_defaults(func=cmd_generate)

    p_validate = sub.add_parser("validate", help="Validate generated infrastructure without building or deploying")
    add_common(p_validate)
    p_validate.set_defaults(func=cmd_validate)

    p_deploy = sub.add_parser("deploy", help="Validate, build, start and verify containers")
    add_common(p_deploy)
    p_deploy.set_defaults(func=cmd_deploy)

    p_test = sub.add_parser("test", help="Run infrastructure, runtime and application checks")
    add_common(p_test)
    p_test.set_defaults(func=cmd_test)

    p_status = sub.add_parser("status", help="Report runtime container status (read-only)")
    add_common(p_status)
    p_status.set_defaults(func=cmd_status)

    p_stop = sub.add_parser("stop", help="Safely stop services (compose down, volumes preserved)")
    add_common(p_stop)
    p_stop.set_defaults(func=cmd_stop)

    p_monitor = sub.add_parser("monitor", help="Run the persistent monitoring loop")
    add_common(p_monitor)
    p_monitor.add_argument("--interval", type=float, default=30.0, help="Seconds between checks")
    p_monitor.add_argument("--iterations", type=int, default=None, help="Stop after N checks (default: forever)")
    p_monitor.add_argument("--max-restarts", type=int, default=3, help="Max restart attempts per service")
    p_monitor.add_argument("--cooldown", type=float, default=60.0, help="Seconds between restarts")
    p_monitor.add_argument("--once", action="store_true", help="Run a single health check")
    p_monitor.add_argument("--quiet", action="store_true", help="Do not echo events to stdout")
    p_monitor.set_defaults(func=cmd_monitor)

    p_report = sub.add_parser("report", help="Generate Markdown and JSON reports from artifacts")
    add_common(p_report)
    p_report.set_defaults(func=cmd_report)

    p_run = sub.add_parser("run", help="Run the full workflow: scan, plan, generate, validate, deploy, test, report")
    add_common(p_run)
    p_run.set_defaults(func=cmd_run)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    except ApprovalDenied as exc:
        print(f"approval denied: {exc}", file=sys.stderr)
        return EXIT_APPROVAL


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
