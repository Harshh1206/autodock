from __future__ import annotations

import json
from pathlib import Path

from autodock.reporting.report_generator import ReportGenerator


def _context():
    return {
        "repository": {
            "project_name": "demo",
            "root": "/tmp/demo",
            "files_scanned": 10,
            "languages": {"Python": 5},
            "frameworks": ["FastAPI"],
            "databases": ["postgresql"],
            "env_files": [".env"],
            "uncertainties": ["confirm runtime datastore"],
        },
        "architecture": {
            "services": [
                {
                    "name": "demo",
                    "kind": "app",
                    "image": "python:3.12-slim",
                    "responsibility": "runs app",
                    "ports": [{"container_port": 8000, "host_port": 8000}],
                    "environment": {"DATABASE_PASSWORD": "topsecretpassword"},
                }
            ],
            "risks": ["publishes a port"],
        },
        "infrastructure": {"files": [{"path": "Dockerfile", "kind": "dockerfile"}]},
        "deployment": {
            "success": True,
            "verified": True,
            "steps": [{"step": "build", "ok": True, "detail": "built"}],
            "logs": "postgres://admin:topsecretpassword@db:5432/app",
        },
        "tests": {
            "summary": {"passed": 1, "failed": 0, "skipped": 1, "not_applicable": 0, "total": 2},
            "results": [{"name": "x", "layer": "infrastructure", "status": "passed", "detail": "ok"}],
        },
        "security": {
            "findings": [
                {
                    "severity": "high",
                    "rule_id": "AD-SEC-001",
                    "title": "Exposed DB port",
                    "resource": "service:db",
                    "recommendation": "do not publish",
                }
            ]
        },
        "failed_operations": ["build failed with password=hunter2"],
        "approvals": [{"action": "deploy", "approved": True, "decided_by": "user", "reason": "ok"}],
    }


def test_report_generates_markdown_and_json(tmp_path: Path):
    paths = ReportGenerator().generate(_context(), tmp_path, "demo")
    md = Path(paths["markdown"]).read_text()
    payload = json.loads(Path(paths["json"]).read_text())
    assert payload["project"] == "demo"
    for section in range(1, 15):
        assert f"## {section}." in md
    assert "Static configuration checks only" in md


def test_report_redacts_secrets(tmp_path: Path):
    paths = ReportGenerator().generate(_context(), tmp_path, "demo")
    md = Path(paths["markdown"]).read_text()
    raw_json = Path(paths["json"]).read_text()
    assert "topsecretpassword" not in md
    assert "hunter2" not in md
    assert "topsecretpassword" not in raw_json
    assert "REDACTED" in md
    payload = json.loads(raw_json)
    service_env = payload["context"]["architecture"]["services"][0]["environment"]
    assert service_env["DATABASE_PASSWORD"] == "***REDACTED***"


def test_report_handles_empty_context(tmp_path: Path):
    paths = ReportGenerator().generate({}, tmp_path, "empty")
    md = Path(paths["markdown"]).read_text(encoding="utf-8")
    assert "# AutoDOCK Report — empty" in md
    assert "No architecture was planned." in md
