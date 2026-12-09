"""Human-readable Markdown and machine-readable JSON reports.

All content is redacted before it is written: sensitive keys, literal secrets
and credentials embedded in URLs are replaced, so reports can be shared.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..utils import (
    REDACTED,
    SENSITIVE_KEY_RE,
    ensure_dir,
    redact_text,
    utc_now_iso,
    write_json,
)

AUTODOCK_VERSION = "1.0"


class ReportGenerator:
    def __init__(self, version: str = AUTODOCK_VERSION) -> None:
        self.version = version

    def generate(
        self,
        context: Dict[str, Any],
        output_dir: Path | str,
        project_name: Optional[str] = None,
    ) -> Dict[str, str]:
        output_dir = Path(output_dir).expanduser().resolve()
        ensure_dir(output_dir)
        clean = self._sanitize(context)
        project = project_name or (clean.get("repository") or {}).get("project_name") or "project"

        markdown = self._render_markdown(clean, project)
        payload = {
            "autodock_version": self.version,
            "generated_at": utc_now_iso(),
            "project": project,
            "context": clean,
        }
        md_path = output_dir / "AUTODOCK_REPORT.md"
        json_path = output_dir / "AUTODOCK_REPORT.json"
        md_path.write_text(markdown + "\n", encoding="utf-8")
        write_json(json_path, payload)
        return {"markdown": str(md_path), "json": str(json_path)}

    # ------------------------------------------------------------------ sanitize
    def _sanitize(self, value: Any) -> Any:
        if isinstance(value, dict):
            result = {}
            for key, item in value.items():
                if SENSITIVE_KEY_RE.search(str(key)) and item not in (None, "", [], {}):
                    result[key] = REDACTED
                else:
                    result[key] = self._sanitize(item)
            return result
        if isinstance(value, list):
            return [self._sanitize(v) for v in value]
        if isinstance(value, str):
            return redact_text(value)
        return value

    # ------------------------------------------------------------------ markdown
    def _render_markdown(self, ctx: Dict[str, Any], project: str) -> str:
        repo = ctx.get("repository") or {}
        arch = ctx.get("architecture") or {}
        infra = ctx.get("infrastructure") or {}
        deployment = ctx.get("deployment") or {}
        tests = ctx.get("tests") or {}
        security = ctx.get("security") or {}
        approvals = ctx.get("approvals") or []
        lines: List[str] = []

        lines.append(f"# AutoDOCK Report — {project}")
        lines.append("")
        lines.append(f"- Generated: {utc_now_iso()}")
        lines.append(f"- AutoDOCK version: {self.version}")
        lines.append("")

        # 1
        lines.append("## 1. Repository Overview")
        lines.append("")
        lines.append(f"- Root: `{repo.get('root', 'n/a')}`")
        lines.append(f"- Files scanned: {repo.get('files_scanned', 0)}")
        lines.append(f"- Languages: {self._inline(repo.get('languages'))}")
        lines.append(f"- Package managers: {self._inline(repo.get('package_managers'))}")
        lines.append(f"- Manifests: {self._inline(repo.get('manifests'))}")
        lines.append(f"- Existing Dockerfiles: {self._inline(repo.get('dockerfiles'))}")
        lines.append(f"- Existing Compose files: {self._inline(repo.get('compose_files'))}")
        lines.append(f"- Environment files (not read): {self._inline(repo.get('env_files'))}")
        lines.append("")

        # 2
        lines.append("## 2. Detected Technology Stack")
        lines.append("")
        lines.append(f"- Frameworks: {self._inline(repo.get('frameworks'))}")
        lines.append(f"- Databases: {self._inline(repo.get('databases'))}")
        lines.append(f"- Caches: {self._inline(repo.get('caches'))}")
        lines.append(f"- Message brokers: {self._inline(repo.get('brokers'))}")
        lines.append(f"- Entry points: {self._inline(repo.get('entry_points'))}")
        self._bullet_list(lines, "Uncertainties", repo.get("uncertainties"))
        self._bullet_list(lines, "Warnings", repo.get("warnings"))
        lines.append("")

        # 3
        lines.append("## 3. Proposed Architecture")
        lines.append("")
        services = arch.get("services") or []
        if services:
            lines.append("| Service | Kind | Image | Ports | Depends on | Persistent volumes |")
            lines.append("| --- | --- | --- | --- | --- | --- |")
            for svc in services:
                ports = ", ".join(self._port_label(p) for p in svc.get("ports") or []) or "-"
                volumes = ", ".join(svc.get("volumes") or []) or "-"
                depends = ", ".join(svc.get("depends_on") or []) or "-"
                lines.append(
                    f"| {svc.get('name')} | {svc.get('kind')} | `{svc.get('image')}` | "
                    f"{ports} | {depends} | {volumes} |"
                )
            lines.append("")
            for svc in services:
                lines.append(f"**{svc.get('name')}** — {svc.get('responsibility')}")
                if svc.get("rationale"):
                    lines.append("")
                    lines.append(f"- Rationale: {svc.get('rationale')}")
                for note in svc.get("security_notes") or []:
                    lines.append(f"- Security: {note}")
                lines.append("")
        else:
            lines.append("No architecture was planned.")
            lines.append("")
        self._bullet_list(lines, "Architecture risks", arch.get("risks"))
        self._bullet_list(lines, "Architecture notes", arch.get("notes"))
        lines.append("")

        # 4
        lines.append("## 4. Implemented Infrastructure")
        lines.append("")
        files = infra.get("files") or []
        if files:
            for item in files:
                lines.append(f"- `{item.get('path')}` ({item.get('kind')})")
        else:
            lines.append("- No infrastructure files were generated.")
        lines.append(f"- Compose file: `{infra.get('compose_file') or 'n/a'}`")
        self._bullet_list(lines, "Generator warnings", infra.get("warnings"))
        lines.append("")

        # 5
        lines.append("## 5. Build Results")
        lines.append("")
        steps = deployment.get("steps") or []
        self._render_steps(lines, [s for s in steps if s.get("step") == "build"], empty="No build was executed.")
        lines.append("")

        # 6
        lines.append("## 6. Deployment Results")
        lines.append("")
        lines.append(f"- Success: **{bool(deployment.get('success'))}**")
        lines.append(f"- Verified: **{bool(deployment.get('verified'))}**")
        if deployment.get("error"):
            lines.append(f"- Error: {deployment.get('error')}")
        self._render_steps(lines, steps, empty="No deployment steps were recorded.")
        if deployment.get("logs"):
            lines.append("")
            lines.append("```")
            lines.append(str(deployment.get("logs"))[-4000:])
            lines.append("```")
        lines.append("")

        # 7
        lines.append("## 7. Container Health")
        lines.append("")
        container_health = ctx.get("container_health") or []
        if container_health:
            lines.append("| Service | State | Health | Restarts |")
            lines.append("| --- | --- | --- | --- |")
            for item in container_health:
                lines.append(
                    f"| {item.get('name')} | {item.get('state', item.get('status', 'unknown'))} | "
                    f"{item.get('health', 'none')} | {item.get('restart_count', 0)} |"
                )
        else:
            lines.append("Container health was not collected (no running deployment).")
        lines.append("")

        # 8
        lines.append("## 8. Application Health")
        lines.append("")
        app_health = ctx.get("application_health") or []
        if app_health:
            for item in app_health:
                lines.append(f"- {item.get('name')}: {item.get('status')} — {item.get('detail', '')}")
        else:
            lines.append("Application endpoint health was not collected.")
        lines.append("")

        # 9
        lines.append("## 9. Automated Test Results")
        lines.append("")
        summary = tests.get("summary") or {}
        if summary:
            lines.append(
                "- Summary: "
                + ", ".join(f"{k}={v}" for k, v in summary.items() if k != "total")
                + f", total={summary.get('total', 0)}"
            )
            lines.append("")
        test_results = tests.get("results") or []
        if test_results:
            lines.append("| Check | Layer | Status | Detail |")
            lines.append("| --- | --- | --- | --- |")
            for item in test_results:
                lines.append(
                    f"| {item.get('name')} | {item.get('layer')} | {item.get('status')} | "
                    f"{self._escape(item.get('detail', ''))} |"
                )
        else:
            lines.append("No automated checks were executed.")
        lines.append("")

        # 10
        lines.append("## 10. Security Findings")
        lines.append("")
        findings = security.get("findings") or []
        lines.append(
            "> Static configuration checks only. This is **not** a full vulnerability "
            "assessment of the application or its dependencies."
        )
        lines.append("")
        if findings:
            lines.append("| Severity | Rule | Finding | Resource | Recommendation |")
            lines.append("| --- | --- | --- | --- | --- |")
            for f in findings:
                lines.append(
                    f"| {f.get('severity')} | {f.get('rule_id')} | {self._escape(f.get('title', ''))} | "
                    f"`{f.get('resource', '')}` | {self._escape(f.get('recommendation', ''))} |"
                )
        else:
            lines.append("No static configuration issues were detected.")
        lines.append("")

        # 11
        lines.append("## 11. Performance Recommendations")
        lines.append("")
        perf = ctx.get("performance") or [
            "Use multi-stage builds and layer caching (already applied to generated Dockerfiles).",
            "Set CPU/memory limits appropriate to measured load.",
            "Pin dependency versions and base image digests for reproducible builds.",
            "Keep images small by excluding build artifacts and secrets via .dockerignore.",
        ]
        for item in perf:
            lines.append(f"- {item}")
        lines.append("")

        # 12
        lines.append("## 12. Failed Operations")
        lines.append("")
        self._bullet_list(lines, None, ctx.get("failed_operations"), empty="None recorded.")
        lines.append("")

        # 13
        lines.append("## 13. Unresolved Issues")
        lines.append("")
        self._bullet_list(lines, None, ctx.get("unresolved"), empty="None recorded.")
        lines.append("")

        # 14
        lines.append("## 14. Suggested Next Actions")
        lines.append("")
        next_actions = ctx.get("next_actions") or [
            "Review generated infrastructure before deploying.",
            "Replace placeholder credentials in .env and never commit them.",
            "Run `autodock deploy` with Docker available and verify health endpoints.",
            "Start `autodock monitor` as a long-running process.",
        ]
        for item in next_actions:
            lines.append(f"- {item}")
        lines.append("")

        # Approvals
        lines.append("## Approval Decisions")
        lines.append("")
        if approvals:
            lines.append("| Action | Approved | Decided by | Reason |")
            lines.append("| --- | --- | --- | --- |")
            for item in approvals:
                lines.append(
                    f"| {item.get('action')} | {item.get('approved')} | "
                    f"{item.get('decided_by')} | {self._escape(item.get('reason', ''))} |"
                )
        else:
            lines.append("No approval decisions were recorded.")
        lines.append("")
        return "\n".join(lines)

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _inline(value: Any) -> str:
        if not value:
            return "none"
        if isinstance(value, dict):
            return ", ".join(f"{k} ({v})" for k, v in value.items())
        if isinstance(value, (list, tuple, set)):
            return ", ".join(str(v) for v in value) if value else "none"
        return str(value)

    @staticmethod
    def _escape(text: Any) -> str:
        return str(text).replace("|", "\\|").replace("\n", " ")

    def _bullet_list(self, lines, title, items, empty: str = "None.") -> None:
        if title:
            lines.append(f"**{title}:**")
        if items:
            for item in items:
                lines.append(f"- {item}")
        else:
            lines.append(f"- {empty}")

    def _render_steps(self, lines, steps, empty: str) -> None:
        if not steps:
            lines.append(empty)
            return
        for step in steps:
            mark = "PASS" if step.get("ok") else "FAIL"
            detail = step.get("detail") or ""
            lines.append(f"- [{mark}] {step.get('step')}: {detail}")

    @staticmethod
    def _port_label(port: Dict[str, Any]) -> str:
        container = port.get("container_port")
        host = port.get("host_port")
        return f"{host}:{container}" if host else f"{container} (internal)"
