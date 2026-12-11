"""Generate reproducible Docker infrastructure from an architecture plan.

Design notes:

* Dockerfiles are written next to the application source (they must be inside
  the build context) with a unique ``Dockerfile.autodock.<service>`` name so an
  existing ``Dockerfile`` is never silently replaced.
* The compose file and ``.env.example`` are written to an output directory.
  Build contexts are absolute so the compose file works from anywhere.
* Existing generated files are only overwritten after explicit approval.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from ..models import ArchitecturePlan, ServiceKind, ServicePlan, to_dict
from ..utils import dedupe, dump_yaml, ensure_dir, load_template, write_json

PYTHON_VERSION = "3.12"
NODE_VERSION = "20"
ENV_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-(.*?))?\}")
SENSITIVE_VAR_RE = re.compile(
    r"(?i)(password|passwd|secret|token|key|credential)"
)


class InfrastructureExistsError(RuntimeError):
    def __init__(self, conflicts: List[str]):
        self.conflicts = conflicts
        super().__init__(
            "Refusing to overwrite existing infrastructure without approval: "
            + ", ".join(conflicts)
        )


@dataclass
class GeneratedFile:
    path: str
    kind: str

    def to_dict(self) -> Dict[str, Any]:
        return to_dict(self)


@dataclass
class GenerationResult:
    files: List[GeneratedFile] = field(default_factory=list)
    conflicts: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    compose_file: Optional[str] = None
    env_example: Optional[str] = None
    dockerfiles: Dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return to_dict(self)


class InfrastructureGenerator:
    def __init__(self, python_version: str = PYTHON_VERSION, node_version: str = NODE_VERSION) -> None:
        self.python_version = python_version
        self.node_version = node_version

    def generate(
        self,
        plan: ArchitecturePlan,
        project_root: Path | str,
        output_dir: Optional[Path | str] = None,
        overwrite_approved: bool = False,
    ) -> GenerationResult:
        project_root = Path(project_root).expanduser().resolve()
        if not project_root.exists():
            raise FileNotFoundError(f"Project root does not exist: {project_root}")
        output_dir = Path(output_dir) if output_dir else project_root / "autodock-out"
        output_dir = output_dir.expanduser().resolve()

        result = GenerationResult()
        app_services = [s for s in plan.services if s.kind == ServiceKind.APP]

        # Always provide a data directory for persistence of generated files.
        ensure_dir(output_dir)

        intended: List[tuple[Path, str, str]] = []  # (path, kind, content)
        for svc in app_services:
            context = (project_root / (svc.build_context or ".")).resolve()
            dockerfile_name = f"Dockerfile.autodock.{svc.name}"
            dockerfile_path = context / dockerfile_name
            content = self._render_dockerfile(svc, project_root)
            svc.dockerfile = dockerfile_name
            intended.append((dockerfile_path, "dockerfile", content))
            result.dockerfiles[svc.name] = str(dockerfile_path)

            ignore_target = context / ".dockerignore"
            ignore_reference = context / ".dockerignore.autodock"
            ignore_content = load_template(".dockerignore")
            if ignore_target.exists():
                result.warnings.append(
                    f"Existing {ignore_target} kept; review {ignore_reference} for suggested rules."
                )
                intended.append((ignore_reference, "dockerignore", ignore_content))
            else:
                intended.append((ignore_target, "dockerignore", ignore_content))

        compose_content = dump_yaml(self._build_compose(plan, project_root, output_dir))
        compose_path = output_dir / "docker-compose.yml"
        intended.append((compose_path, "compose", compose_content))

        env_content = self._build_env_example(plan)
        env_path = output_dir / ".env.example"
        intended.append((env_path, "env", env_content))

        health_path = output_dir / "autodock-healthcheck.sh"
        intended.append((health_path, "script", self._health_script()))

        # Detect conflicts before writing anything.
        for path, _kind, _content in intended:
            if path.exists():
                result.conflicts.append(str(path))

        if result.conflicts and not overwrite_approved:
            raise InfrastructureExistsError(result.conflicts)

        for path, kind, content in intended:
            ensure_dir(path.parent)
            path.write_text(content, encoding="utf-8")
            if kind == "script":
                mode = path.stat().st_mode
                path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            result.files.append(GeneratedFile(path=str(path), kind=kind))

        manifest = {
            "project": plan.project_name,
            "files": [f.to_dict() for f in result.files],
            "warnings": result.warnings,
            "compose_file": str(compose_path),
        }
        write_json(output_dir / "generated-files.json", manifest)

        result.compose_file = str(compose_path)
        result.env_example = str(env_path)
        return result

    # ------------------------------------------------------------------ dockerfile
    def _render_dockerfile(self, svc: ServicePlan, project_root: Path) -> str:
        language = (svc.language or "").lower()
        if language == "java":
            gradle = self._java_uses_gradle(project_root, svc)
            template = load_template("Dockerfile.java-gradle" if gradle else "Dockerfile.java-maven")
        elif language.startswith("javascript"):
            template = load_template("Dockerfile.node")
        else:
            template = load_template("Dockerfile.python")

        port = svc.ports[0].container_port if svc.ports else 8000
        cmd = self._dockerfile_cmd(svc)
        rendered = (
            template.replace("__PYTHON_VERSION__", self.python_version)
            .replace("__NODE_VERSION__", self.node_version)
            .replace("__PORT__", str(port))
            .replace("__CMD__", cmd)
        )
        return rendered.rstrip() + "\n"

    def _java_uses_gradle(self, project_root: Path, svc: ServicePlan) -> bool:
        base = (project_root / (svc.build_context or ".")).resolve()
        return (base / "build.gradle").exists() or (base / "build.gradle.kts").exists()

    @staticmethod
    def _dockerfile_cmd(svc: ServicePlan) -> str:
        if not svc.command:
            # Explicit placeholder; validation should fail this.
            return 'CMD ["sh", "-c", "echo AutoDOCK: no start command detected; set command explicitly && exit 1"]'
        if (svc.language or "").lower() == "java":
            return 'CMD ["sh", "-c", ' + json.dumps(svc.command) + "]"
        try:
            argv = shlex.split(svc.command)
        except ValueError:
            argv = [svc.command]
        return "CMD " + json.dumps(argv)

    # ------------------------------------------------------------------ compose
    def _build_compose(self, plan: ArchitecturePlan, project_root: Path, output_dir: Path) -> Dict[str, Any]:
        has_health = {s.name: bool(s.healthcheck) for s in plan.services}
        services: Dict[str, Any] = {}

        for svc in plan.services:
            entry: Dict[str, Any] = {"image": svc.image}
            if svc.kind == ServiceKind.APP:
                context = (project_root / (svc.build_context or ".")).resolve()
                # Use a portable, repo-relative context so the compose file works on
                # Linux/Windows/CI and is not tied to the generating machine's path.
                try:
                    context_value = os.path.relpath(context, output_dir).replace(os.sep, "/")
                except Exception:
                    # Fall back to a path relative to project root if relpath fails (e.g. different drives).
                    context_value = os.path.relpath(context, project_root).replace(os.sep, "/")
                entry["image"] = f"{plan.project_name}-{svc.name}:latest"
                entry["build"] = {
                    "context": context_value,
                    "dockerfile": svc.dockerfile or "Dockerfile",
                }
            if svc.restart:
                entry["restart"] = svc.restart
            if svc.command and (svc.language or "").lower() != "java":
                entry["command"] = svc.command
            if svc.environment:
                entry["environment"] = dict(svc.environment)
            published = []
            for p in svc.ports:
                if not p.published:
                    continue
                val = p.compose_value()
                # Default to localhost binding for safety unless an explicit host IP is present.
                if ":" in val and not val.startswith("127.0.0.1:") and not val.startswith("0.0.0.0:") and not val.startswith("[::1]:"):
                    # value is host:container[/proto] with numeric host; bind localhost by default
                    host_part = val.split(":",1)[0]
                    if host_part.isdigit():
                        val = f"127.0.0.1:{val}"
                published.append(val)
            internal = [str(p.container_port) for p in svc.ports if not p.published]
            if published:
                entry["ports"] = published
            if internal:
                entry["expose"] = internal
            if svc.volumes:
                entry["volumes"] = list(svc.volumes)
            if svc.depends_on:
                entry["depends_on"] = {
                    dep: {"condition": "service_healthy" if has_health.get(dep) else "service_started"}
                    for dep in svc.depends_on
                }
            if svc.networks:
                entry["networks"] = list(svc.networks)
            if svc.healthcheck and svc.healthcheck.enabled:
                entry["healthcheck"] = svc.healthcheck.to_compose()
            if svc.user:
                entry["user"] = svc.user
            entry["security_opt"] = ["no-new-privileges:true"]
            if svc.resource_limits:
                entry["deploy"] = {
                    "resources": {
                        "limits": {
                            "cpus": svc.resource_limits.get("cpus", "1.0"),
                            "memory": svc.resource_limits.get("memory", "512M"),
                        }
                    }
                }
            services[svc.name] = entry

        compose: Dict[str, Any] = {
            "name": plan.project_name,
            "services": services,
            "networks": plan.networks or {f"{plan.project_name}-net": {"driver": "bridge"}},
        }
        if plan.volumes:
            compose["volumes"] = plan.volumes
        return compose

    # ------------------------------------------------------------------ env example
    def _build_env_example(self, plan: ArchitecturePlan) -> str:
        defaults: Dict[str, str] = {}
        sources: List[str] = []
        for svc in plan.services:
            sources.extend(str(v) for v in svc.environment.values())
            if svc.command:
                sources.append(svc.command)
            if svc.healthcheck:
                sources.extend(str(t) for t in svc.healthcheck.test)
            for vol in svc.volumes:
                sources.append(vol)
        # also include required keys detected from .env.example (names only, never values)
        try:
            inv = plan.source_inventory or {}
            for s in inv.get("services", []) or []:
                for key in s.get("env_keys", []) or []:
                    defaults.setdefault(str(key), "")
        except Exception:
            pass
        for text in sources:
            for match in ENV_VAR_RE.finditer(text):
                name, default = match.group(1), match.group(2)
                if default is None or default == "":
                    default = "change-me" if SENSITIVE_VAR_RE.search(name) else ""
                defaults.setdefault(name, default)

        lines = [
            "# AutoDOCK generated environment example.",
            "# Copy to .env in this directory and replace placeholder values.",
            "# Never commit real credentials.",
            "",
        ]
        for name in sorted(defaults):
            value = defaults[name]
            if SENSITIVE_VAR_RE.search(name) and value in ("", "change-me"):
                lines.append(f"# SECRET: replace before deploying")
                value = "change-me"
            lines.append(f"{name}={value}")
        if len(lines) == 4:
            lines.append("# No environment variables were required by this architecture.")
        return "\n".join(lines) + "\n"

    @staticmethod
    def _health_script() -> str:
        return """#!/usr/bin/env sh
# AutoDOCK generated operational health helper.
set -eu
COMPOSE_FILE="$(dirname "$0")/docker-compose.yml"
if command -v docker >/dev/null 2>&1; then
  docker compose -f "$COMPOSE_FILE" ps
else
  echo "docker is not installed or not on PATH" >&2
  exit 1
fi
"""

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def collect_services(plan: ArchitecturePlan) -> Set[str]:
        return {s.name for s in plan.services}
