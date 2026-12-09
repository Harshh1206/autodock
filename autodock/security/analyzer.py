"""Static security and risk analysis for generated/detected infrastructure.

This module performs configuration checks only. A clean result is *not* a
vulnerability assessment of the application or its dependencies.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..models import ArchitecturePlan, Finding, Severity
from ..utils import load_yaml, read_text_safe

SEVERITY_ORDER = {
    Severity.CRITICAL: 0,
    Severity.HIGH: 1,
    Severity.MEDIUM: 2,
    Severity.LOW: 3,
    Severity.INFO: 4,
}

SECRET_PATTERNS = [
    (re.compile(r"AKIA[0-9A-Z]{16}"), "AWS access key"),
    (re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"), "private key"),
    (re.compile(r"(?i)(password|passwd|secret|token|api[_-]?key)\s*[:=]\s*['\"]?[^\s'\"${}]+"),
     "hardcoded credential"),
]
SENSITIVE_ENV_RE = re.compile(r"(?i)(password|passwd|secret|token|api[_-]?key|private[_-]?key)")
PLACEHOLDER_VALUES = {"", "change-me", "changeme", "example", "xxxxxxxx", "***redacted***"}
DB_IMAGES = ("postgres", "mysql", "mariadb", "mongo", "redis", "rabbitmq", "kafka")
HOST_PATH_RE = re.compile(r"^(?:[A-Za-z]:[\\/]|/|~)")


def severity_order(finding: Finding) -> int:
    return SEVERITY_ORDER.get(finding.severity, 99)


class SecurityAnalyzer:
    def analyze(
        self,
        compose_file: Optional[Path | str] = None,
        compose: Optional[Dict[str, Any]] = None,
        dockerfiles: Optional[Dict[str, str]] = None,
        plan: Optional[ArchitecturePlan] = None,
        env_example: Optional[Path | str] = None,
    ) -> List[Finding]:
        if compose is None and compose_file is not None:
            compose_path = Path(compose_file)
            if compose_path.exists():
                try:
                    compose = load_yaml(compose_path)
                except Exception:  # noqa: BLE001 - invalid compose handled elsewhere
                    compose = {}
        compose = compose or {}
        services = compose.get("services") or {}

        findings: List[Finding] = []
        findings.extend(self._check_compose_services(services))
        findings.extend(self._check_compose_volumes(services))
        findings.extend(self._check_env_example(env_example))
        for name, path in (dockerfiles or {}).items():
            findings.extend(self._check_dockerfile(name, Path(path)))
        if plan is not None:
            findings.extend(self._check_plan(plan))
        findings.sort(key=severity_order)
        return findings

    # ------------------------------------------------------------------ compose
    def _check_compose_services(self, services: Dict[str, Any]) -> List[Finding]:
        findings: List[Finding] = []
        for name, svc in services.items():
            if not isinstance(svc, dict):
                continue
            image = str(svc.get("image", ""))
            ports = svc.get("ports") or []
            if self._is_database(image) and ports:
                findings.append(
                    self._finding(
                        "AD-SEC-001", "Database port exposed to host", Severity.HIGH, f"service:{name}",
                        f"Service '{name}' publishes ports {ports}.",
                        "Remove published ports for data stores; keep them on the internal network.",
                    )
                )
            for mapping in ports:
                mapping_str = str(mapping)
                if ":" in mapping_str and not mapping_str.startswith("127.0.0.1:"):
                    findings.append(
                        self._finding(
                            "AD-SEC-002", "Port bound to all host interfaces", Severity.MEDIUM,
                            f"service:{name}",
                            f"Service '{name}' publishes {mapping_str} on every interface.",
                            "Bind to 127.0.0.1 for local-only access or place behind a reverse proxy.",
                        )
                    )
                    break
            if svc.get("privileged") is True:
                findings.append(
                    self._finding(
                        "AD-SEC-003", "Privileged container", Severity.CRITICAL, f"service:{name}",
                        f"Service '{name}' runs privileged.",
                        "Remove privileged mode; grant only specific capabilities if truly required.",
                    )
                )
            if svc.get("cap_add"):
                findings.append(
                    self._finding(
                        "AD-SEC-004", "Extra Linux capabilities", Severity.MEDIUM, f"service:{name}",
                        f"Service '{name}' adds capabilities {svc.get('cap_add')}.",
                        "Drop unnecessary capabilities; prefer docker's default set.",
                    )
                )
            if str(svc.get("user", "")).lower() in {"root", "0"}:
                findings.append(
                    self._finding(
                        "AD-SEC-005", "Container runs as root", Severity.HIGH, f"service:{name}",
                        f"Service '{name}' sets user root.",
                        "Run as a dedicated non-root user.",
                    )
                )
            if not svc.get("healthcheck"):
                findings.append(
                    self._finding(
                        "AD-SEC-006", "Missing health check", Severity.LOW, f"service:{name}",
                        f"Service '{name}' has no health check.",
                        "Add a healthcheck so orchestration and monitoring can detect failure.",
                    )
                )
            deploy = svc.get("deploy") or {}
            limits = (deploy.get("resources") or {}).get("limits") if isinstance(deploy, dict) else None
            if not limits:
                findings.append(
                    self._finding(
                        "AD-SEC-007", "Missing resource limits", Severity.LOW, f"service:{name}",
                        f"Service '{name}' defines no CPU/memory limits.",
                        "Set deploy.resources.limits to avoid noisy-neighbour resource exhaustion.",
                    )
                )
            findings.extend(self._check_environment(name, svc.get("environment")))
        return findings

    def _check_environment(self, name: str, environment: Any) -> List[Finding]:
        findings: List[Finding] = []
        if isinstance(environment, dict):
            items = environment.items()
        elif isinstance(environment, list):
            items = []
            for entry in environment:
                if isinstance(entry, str) and "=" in entry:
                    key, value = entry.split("=", 1)
                    items.append((key, value))
        else:
            items = []
        for key, value in items:
            key_s, val_s = str(key), str(value)
            if not SENSITIVE_ENV_RE.search(key_s):
                continue
            if "${" in val_s or val_s.strip().lower() in PLACEHOLDER_VALUES:
                continue
            findings.append(
                self._finding(
                    "AD-SEC-008", "Hardcoded secret in environment", Severity.CRITICAL,
                    f"service:{name}:{key_s}",
                    f"Environment variable '{key_s}' appears to contain a literal secret.",
                    "Use an environment file or secret manager; never commit literal credentials.",
                )
            )
            break
        for key, value in items:
            key_s, val_s = str(key), str(value).lower()
            if key_s.upper() in {"DEBUG"} and val_s in {"1", "true", "yes"}:
                findings.append(
                    self._finding(
                        "AD-SEC-009", "Debug mode enabled", Severity.MEDIUM, f"service:{name}:{key_s}",
                        f"'{key_s}' is enabled in the container environment.",
                        "Disable debug mode in deployed environments.",
                    )
                )
        return findings

    def _check_compose_volumes(self, services: Dict[str, Any]) -> List[Finding]:
        findings: List[Finding] = []
        for name, svc in services.items():
            if not isinstance(svc, dict):
                continue
            for volume in svc.get("volumes") or []:
                source = ""
                if isinstance(volume, str):
                    source = volume.split(":", 1)[0]
                elif isinstance(volume, dict):
                    source = str(volume.get("source", ""))
                if "docker.sock" in source:
                    findings.append(
                        self._finding(
                            "AD-SEC-010", "Docker socket mounted", Severity.CRITICAL, f"service:{name}",
                            f"Service '{name}' mounts the Docker socket ({source}).",
                            "Avoid mounting docker.sock; it grants effective host root access.",
                        )
                    )
                elif source == "/" or source.startswith("/etc") or source.startswith("/home"):
                    findings.append(
                        self._finding(
                            "AD-SEC-011", "Sensitive host path mounted", Severity.HIGH, f"service:{name}",
                            f"Service '{name}' bind-mounts sensitive host path '{source}'.",
                            "Use named volumes and mount only the specific directory required.",
                        )
                    )
        return findings

    # ------------------------------------------------------------------ dockerfile
    def _check_dockerfile(self, service: str, path: Path) -> List[Finding]:
        if not path.exists():
            return []
        text = read_text_safe(path) or ""
        findings: List[Finding] = []
        users = [
            ln.split(None, 1)[1].strip()
            for ln in text.splitlines()
            if ln.strip().upper().startswith("USER ")
        ]
        if not users or any(u.lower() in {"root", "0"} for u in users):
            findings.append(
                self._finding(
                    "AD-SEC-012", "Dockerfile runs as root", Severity.HIGH, f"dockerfile:{service}",
                    f"{path.name} has no non-root USER instruction.",
                    "Create and switch to a dedicated non-root user.",
                )
            )
        froms = [
            ln.split()[1]
            for ln in text.splitlines()
            if ln.strip().upper().startswith("FROM ")
        ]
        for image in froms:
            if "@sha256:" in image:
                continue
            tag = image.rsplit(":", 1)[-1] if ":" in image.rsplit("/", 1)[-1] else ""
            if not tag or tag == "latest":
                findings.append(
                    self._finding(
                        "AD-SEC-013", "Unpinned base image", Severity.MEDIUM, f"dockerfile:{service}",
                        f"Base image '{image}' is not pinned to a specific tag or digest.",
                        "Pin base images to a version tag or digest for reproducibility.",
                    )
                )
        for pattern, label in SECRET_PATTERNS:
            for match in pattern.finditer(text):
                snippet = match.group(0)
                if "${" in snippet or "change-me" in snippet.lower():
                    continue
                findings.append(
                    self._finding(
                        "AD-SEC-014", f"Possible secret in Dockerfile ({label})", Severity.CRITICAL,
                        f"dockerfile:{service}",
                        f"{path.name} contains a value resembling a {label}.",
                        "Remove secrets from Dockerfiles and inject them at runtime.",
                    )
                )
                break
        if "HEALTHCHECK" not in text.upper():
            findings.append(
                self._finding(
                    "AD-SEC-015", "No Dockerfile HEALTHCHECK", Severity.INFO, f"dockerfile:{service}",
                    f"{path.name} relies on Compose for health checks.",
                    "Ensure the Compose service defines a healthcheck.",
                )
            )
        return findings

    # ------------------------------------------------------------------ env example
    def _check_env_example(self, env_example: Optional[Path | str]) -> List[Finding]:
        if not env_example:
            return []
        path = Path(env_example)
        if not path.exists():
            return []
        text = read_text_safe(path) or ""
        findings: List[Finding] = []
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            if SENSITIVE_ENV_RE.search(key) and value.strip().lower() not in PLACEHOLDER_VALUES and "${" not in value:
                findings.append(
                    self._finding(
                        "AD-SEC-016", "Non-placeholder secret in env example", Severity.MEDIUM,
                        f"env:{key}",
                        f"{path.name} contains a non-placeholder value for '{key}'.",
                        "Replace with a placeholder; keep real secrets out of the repository.",
                    )
                )
        return findings

    # ------------------------------------------------------------------ plan
    def _check_plan(self, plan: ArchitecturePlan) -> List[Finding]:
        findings: List[Finding] = []
        for svc in plan.services:
            if svc.kind.value == "database" or svc.kind.value == "cache":
                if any(p.published for p in svc.ports):
                    findings.append(
                        self._finding(
                            "AD-SEC-017", "Data store planned with published port", Severity.HIGH,
                            f"service:{svc.name}",
                            f"Plan publishes a port for {svc.name}.",
                            "Do not publish data-store ports on the host.",
                        )
                    )
        return findings

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _is_database(image: str) -> bool:
        lowered = image.lower()
        return any(token in lowered for token in DB_IMAGES)

    @staticmethod
    def _finding(rule_id, title, severity, resource, detail, recommendation) -> Finding:
        return Finding(
            rule_id=rule_id,
            title=title,
            severity=severity,
            resource=resource,
            detail=detail,
            recommendation=recommendation,
        )
