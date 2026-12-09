from __future__ import annotations

from pathlib import Path

from autodock.models import Severity
from autodock.security.analyzer import SecurityAnalyzer


def _rules(findings):
    return {f.rule_id for f in findings}


def test_risky_compose_findings(tmp_path: Path):
    compose = {
        "services": {
            "web": {
                "image": "nginx:1.27",
                "ports": ["8080:80"],
                "privileged": True,
                "cap_add": ["SYS_ADMIN"],
                "environment": {"API_KEY": "supersecretvalue"},
                "volumes": ["/var/run/docker.sock:/var/run/docker.sock"],
            },
            "db": {"image": "postgres:16-alpine", "ports": ["5432:5432"]},
        }
    }
    findings = SecurityAnalyzer().analyze(compose=compose)
    rules = _rules(findings)
    assert "AD-SEC-001" in rules  # db port published
    assert "AD-SEC-003" in rules  # privileged
    assert "AD-SEC-004" in rules  # extra capabilities
    assert "AD-SEC-008" in rules  # hardcoded secret
    assert "AD-SEC-010" in rules  # docker socket
    severities = {f.severity for f in findings}
    assert Severity.CRITICAL in severities
    assert Severity.HIGH in severities


def test_dockerfile_findings(tmp_path: Path):
    path = tmp_path / "Dockerfile"
    path.write_text(
        "FROM python:latest\nENV API_KEY=abcd1234\nCMD ['python','app.py']\n",
        encoding="utf-8",
    )
    findings = SecurityAnalyzer().analyze(dockerfiles={"app": str(path)})
    rules = _rules(findings)
    assert "AD-SEC-012" in rules  # root
    assert "AD-SEC-013" in rules  # unpinned
    assert "AD-SEC-014" in rules  # possible secret
    assert "AD-SEC-015" in rules  # no healthcheck (info)


def test_env_example_non_placeholder_secret(tmp_path: Path):
    env = tmp_path / ".env.example"
    env.write_text("POSTGRES_PASSWORD=realpassword\nSAFE=value\n", encoding="utf-8")
    findings = SecurityAnalyzer().analyze(env_example=env)
    assert any(f.rule_id == "AD-SEC-016" for f in findings)


def test_clean_compose_has_no_high_or_critical(tmp_path: Path):
    compose = {
        "services": {
            "web": {
                "image": "nginx:1.27-alpine",
                "user": "101",
                "ports": ["127.0.0.1:8080:80"],
                "healthcheck": {"test": ["CMD", "true"]},
                "deploy": {"resources": {"limits": {"cpus": "1.0", "memory": "256M"}}},
            }
        }
    }
    findings = SecurityAnalyzer().analyze(compose=compose)
    assert not [f for f in findings if f.severity in {Severity.CRITICAL, Severity.HIGH}]


def test_placeholder_secret_is_not_flagged():
    compose = {
        "services": {
            "web": {
                "image": "nginx:1.27-alpine",
                "environment": {"POSTGRES_PASSWORD": "${POSTGRES_PASSWORD:-change-me}"},
                "healthcheck": {"test": ["CMD", "true"]},
                "deploy": {"resources": {"limits": {"cpus": "1", "memory": "1G"}}},
            }
        }
    }
    findings = SecurityAnalyzer().analyze(compose=compose)
    assert not [f for f in findings if f.rule_id == "AD-SEC-008"]
