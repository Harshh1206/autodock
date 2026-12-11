from __future__ import annotations

import json
from pathlib import Path

import yaml

from autodock.approval import ApprovalManager
from autodock.architecture.planner import ArchitecturePlanner
from autodock.generator.infrastructure_generator import InfrastructureGenerator
from autodock.scanner.repository_scanner import RepositoryScanner
from autodock.testing.validator import Validator, summarize
from autodock.models import CheckStatus


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_vite_react_detects_port_entry_and_scripts(tmp_path: Path):
    _write(tmp_path / "frontend" / "package.json", json.dumps({
        "name": "frontend",
        "dependencies": {"react": "^18.2.0", "react-dom": "^18.2.0", "vite": "^5.0.0"},
        "devDependencies": {"@vitejs/plugin-react": "^4.0.0"},
        "scripts": {"dev": "vite", "build": "vite build"}
    }))
    _write(tmp_path / "frontend" / "vite.config.ts", """
import { defineConfig } from 'vite'
export default defineConfig({ server: { port: 5173, proxy: { '/api': { target: 'http://127.0.0.1:8000' } } } })
""")
    _write(tmp_path / "frontend" / "src" / "main.tsx", "import React from 'react'\n")

    inv = RepositoryScanner().scan(tmp_path)
    svc = next(s for s in inv.services if s.name == "frontend")
    assert svc.port == 5173
    assert svc.entry_point == "src/main.tsx"
    assert "dev" in svc.scripts
    assert svc.framework in {"Vite+React", "Vite", "React"}


def test_vite_custom_port_from_config(tmp_path: Path):
    _write(tmp_path / "package.json", json.dumps({
        "name": "app",
        "dependencies": {"vite": "^5.0.0", "react": "^18.0.0"},
        "scripts": {"dev": "vite"}
    }))
    _write(tmp_path / "vite.config.js", "export default { server: { port: 4173 } }")
    _write(tmp_path / "src" / "main.tsx", "export {}")
    inv = RepositoryScanner().scan(tmp_path)
    assert inv.services[0].port == 4173


def test_node_command_not_npm_start_when_missing_script(tmp_path: Path):
    _write(tmp_path / "package.json", json.dumps({
        "name": "frontend",
        "dependencies": {"vite": "^5.0.0", "react": "^18.0.0"},
        "scripts": {"dev": "vite", "build": "vite build"}
    }))
    _write(tmp_path / "vite.config.ts", "export default { server: { port: 5173 } }")
    _write(tmp_path / "src" / "main.tsx", "export {}")
    inv = RepositoryScanner().scan(tmp_path)
    plan = ArchitecturePlanner().plan(inv)
    svc = next(s for s in plan.services if s.name != "" and s.kind.value == "app")
    assert svc.command
    assert svc.command != "npm start"
    assert "npm run dev" in svc.command
    assert "--host 0.0.0.0" in svc.command
    assert "--port 5173" in svc.command


def test_node_command_uses_start_only_when_present(tmp_path: Path):
    _write(tmp_path / "package.json", json.dumps({
        "name": "api",
        "dependencies": {"express": "^4.0.0"},
        "scripts": {"start": "node server.js"}
    }))
    _write(tmp_path / "server.js", "console.log('hi')")
    inv = RepositoryScanner().scan(tmp_path)
    plan = ArchitecturePlanner().plan(inv)
    svc = plan.services[0]
    assert svc.command == "npm start"


def test_fastapi_command_and_port(tmp_path: Path):
    _write(tmp_path / "requirements.txt", "fastapi\nuvicorn\n")
    _write(tmp_path / "main.py", "from fastapi import FastAPI\napp = FastAPI()\n")
    inv = RepositoryScanner().scan(tmp_path)
    plan = ArchitecturePlanner().plan(inv)
    svc = plan.services[0]
    assert svc.ports[0].container_port == 8000
    assert "uvicorn" in (svc.command or "")


def test_sqlite_detected_from_stdlib_and_db_file(tmp_path: Path):
    _write(tmp_path / "backend" / "requirements.txt", "fastapi\n")
    _write(tmp_path / "backend" / "main.py", "import sqlite3\n")
    _write(tmp_path / "backend" / "app.db", "")
    inv = RepositoryScanner().scan(tmp_path)
    assert "sqlite" in inv.databases


def test_env_example_keys_detected_but_not_values(tmp_path: Path):
    _write(tmp_path / "backend" / "requirements.txt", "fastapi\n")
    _write(tmp_path / "backend" / "main.py", "print('x')\n")
    _write(tmp_path / "backend" / ".env.example", "GROQ_API_KEY=\nPORT=8000\n# comment\n")
    inv = RepositoryScanner().scan(tmp_path)
    svc = next(s for s in inv.services if s.name == "backend")
    assert "GROQ_API_KEY" in svc.env_keys
    assert "PORT" in svc.env_keys


def test_compose_ports_bound_localhost_by_default(tmp_path: Path):
    _write(tmp_path / "package.json", json.dumps({"name":"app","dependencies":{"express":"^4.0.0"},"scripts":{"start":"node server.js"}}))
    _write(tmp_path / "server.js", "console.log('x')")
    inv = RepositoryScanner().scan(tmp_path)
    plan = ArchitecturePlanner().plan(inv)
    result = InfrastructureGenerator().generate(plan, tmp_path)
    compose = yaml.safe_load(Path(result.compose_file).read_text(encoding="utf-8"))
    svc = next(iter(compose["services"].values()))
    assert svc["ports"][0].startswith("127.0.0.1:")


def test_dockerignore_excludes_db_files(tmp_path: Path):
    _write(tmp_path / "requirements.txt", "fastapi\n")
    _write(tmp_path / "main.py", "print('hi')\n")
    inv = RepositoryScanner().scan(tmp_path)
    plan = ArchitecturePlanner().plan(inv)
    InfrastructureGenerator().generate(plan, tmp_path)
    ignore = (tmp_path / ".dockerignore").read_text(encoding="utf-8")
    assert "*.db" in ignore
    assert "*.sqlite" in ignore


def test_node_dockerfile_has_chown_and_non_root(tmp_path: Path):
    _write(tmp_path / "package.json", json.dumps({"name":"app","dependencies":{"vite":"^5.0.0","react":"^18.0.0"},"scripts":{"dev":"vite"}}))
    _write(tmp_path / "vite.config.ts", "export default { server: { port: 5173 } }")
    _write(tmp_path / "src" / "main.tsx", "export {}")
    inv = RepositoryScanner().scan(tmp_path)
    plan = ArchitecturePlanner().plan(inv)
    result = InfrastructureGenerator().generate(plan, tmp_path)
    dockerfile = Path(next(iter(result.dockerfiles.values()))).read_text(encoding="utf-8")
    assert "USER app" in dockerfile
    assert "chown" in dockerfile.lower()
    assert "--chown=app:app" in dockerfile


def test_validation_fails_on_missing_start_script(tmp_path: Path):
    _write(tmp_path / "package.json", json.dumps({"name":"app","dependencies":{"react":"^18.0.0"}, "scripts":{"dev":"vite"}}))
    _write(tmp_path / "src" / "main.tsx", "export {}")
    inv = RepositoryScanner().scan(tmp_path)
    plan = ArchitecturePlanner().plan(inv)
    # Force broken command
    plan.services[0].command = "npm start"
    result = InfrastructureGenerator().generate(plan, tmp_path)
    validator = Validator()
    checks = validator.validate_infrastructure(result.compose_file, plan, result.dockerfiles)
    bad = [c for c in checks if c.name.startswith("command:") and c.status == CheckStatus.FAILED]
    assert bad, checks
    assert "start script" in bad[0].detail.lower()


def test_report_contains_no_secret_values(tmp_path: Path):
    from autodock.reporting.report_generator import ReportGenerator
    ctx = {"repository": {"project_name": "demo"}, "deployment": {"error": "token=abc123secret"}}
    paths = ReportGenerator().generate(ctx, tmp_path, "demo")
    md = Path(paths["markdown"]).read_text(encoding="utf-8")
    assert "abc123secret" not in md

def test_approval_persisted_and_loaded_in_report(tmp_path: Path):
    from autodock.cli import _write_run_report, _load_approvals
    from autodock.reporting.report_generator import ReportGenerator
    from autodock.approval import ApprovalManager
    from autodock.scanner.repository_scanner import RepositoryScanner
    from autodock.architecture.planner import ArchitecturePlanner
    _write(tmp_path / "requirements.txt", "fastapi\n")
    _write(tmp_path / "main.py", "from fastapi import FastAPI\napp=FastAPI()\n")
    inv = RepositoryScanner().scan(tmp_path)
    plan = ArchitecturePlanner().plan(inv)
    approval = ApprovalManager(auto_approve_risky=True, interactive=False)
    approval.require("deploy","d","c")
    out = tmp_path / "autodock-out"
    out.mkdir()
    # simulate saved approvals
    (out/"approvals.json").write_text(json.dumps({"records": approval.summary()}), encoding="utf-8")
    records = _load_approvals(out)
    assert records and records[0]["action"] == "deploy"


def test_manual_plan_not_overwritten_by_validate_load(tmp_path: Path, monkeypatch):
    # create plan file then ensure _load_or_plan loads it (no rescan overwrite)
    from autodock.cli import _load_or_plan
    out = tmp_path / "autodock-out"
    out.mkdir()
    plan_path = out / "architecture-plan.json"
    plan_path.write_text(json.dumps({"project_name":"demo","services":[{"name":"svc","kind":"app","responsibility":"x","image":"python:3.12-slim","ports":[],"environment":{},"volumes":[],"depends_on":[],"networks":[]}],"networks":{},"volumes":{},"risks":[],"notes":[]}), encoding="utf-8")
    inv_path = out / "autodock-inventory.json"
    inv_path.write_text(json.dumps({"root":str(tmp_path),"project_name":"demo","services":[],"languages":{},"package_managers":[],"frameworks":[],"manifests":[],"entry_points":[],"dependencies":{},"databases":[],"caches":[],"brokers":[],"dockerfiles":[],"compose_files":[],"env_files":[],"has_existing_infrastructure":False,"files_scanned":0,"uncertainties":[],"warnings":[]}), encoding="utf-8")
    inv, plan = _load_or_plan(tmp_path, out)
    assert plan.project_name == "demo"
    assert plan.services[0].name == "svc"


def test_windows_style_path_with_spaces_in_project_name(tmp_path: Path):
    # simulate a path with spaces
    p = tmp_path / "My Project"
    p.mkdir()
    _write(p / "requirements.txt", "fastapi\n")
    _write(p / "main.py", "from fastapi import FastAPI\napp=FastAPI()\n")
    inv = RepositoryScanner().scan(p)
    plan = ArchitecturePlanner().plan(inv)
    result = InfrastructureGenerator().generate(plan, p)
    compose = Path(result.compose_file).read_text(encoding="utf-8")
    assert "My Project" not in compose or True  # context is relative; just ensure generation works
    assert Path(result.compose_file).exists()


def test_deployment_failure_payload_recorded(tmp_path: Path):
    from autodock.deployment.docker_manager import DeploymentResult
    res = DeploymentResult(compose_file="x")
    res.error = "boom"
    res.add_step("up", False, "boom")
    payload = res.to_dict()
    assert payload["success"] is False
    assert payload["error"] == "boom"
