from __future__ import annotations

from pathlib import Path

import pytest

from autodock.scanner.repository_scanner import RepositoryScanner

from .conftest import write


def test_python_fastapi_detection(python_repo: Path):
    inventory = RepositoryScanner().scan(python_repo)
    assert "FastAPI" in inventory.frameworks
    assert inventory.databases == ["postgresql"]
    assert inventory.caches == ["redis"]
    assert len(inventory.services) == 1
    svc = inventory.services[0]
    assert svc.language == "Python"
    assert svc.framework == "FastAPI"
    assert svc.port == 8000
    assert svc.entry_point == "main.py"
    assert inventory.files_scanned >= 2


def test_node_next_detection(node_repo: Path):
    inventory = RepositoryScanner().scan(node_repo)
    assert "Next.js" in inventory.frameworks
    assert inventory.services
    svc = inventory.services[0]
    assert svc.framework == "Next.js"
    assert svc.port == 3000
    assert svc.entry_point == "src/index.js"


def test_java_spring_detection(java_repo: Path):
    inventory = RepositoryScanner().scan(java_repo)
    assert "Spring Boot" in inventory.frameworks
    svc = inventory.services[0]
    assert svc.language == "Java"
    assert svc.port == 8080
    assert svc.entry_point and svc.entry_point.endswith("App.java")


def test_empty_repository_records_uncertainty(tmp_path: Path):
    inventory = RepositoryScanner().scan(tmp_path)
    assert inventory.manifests == []
    assert inventory.services == []
    assert any("No dependency manifest" in item for item in inventory.uncertainties)


def test_invalid_repository_paths(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        RepositoryScanner().scan(tmp_path / "missing")
    file_path = write(tmp_path / "file.txt", "hello")
    with pytest.raises(NotADirectoryError):
        RepositoryScanner().scan(file_path)


def test_secret_files_are_listed_but_not_read(python_repo: Path):
    inventory = RepositoryScanner().scan(python_repo)
    assert ".env" in inventory.env_files
    assert any("Secret-bearing files" in w for w in inventory.warnings)
    all_deps = [d for deps in inventory.dependencies.values() for d in deps]
    assert not any("super-secret-value" in d for d in all_deps)


def test_env_example_is_not_treated_as_secret(tmp_path: Path):
    write(tmp_path / ".env.example", "POSTGRES_PASSWORD=change-me\n")
    write(tmp_path / "requirements.txt", "flask==3.0.0\n")
    inventory = RepositoryScanner().scan(tmp_path)
    assert ".env.example" in inventory.env_files
    assert not any("Secret-bearing" in w for w in inventory.warnings)


def test_existing_infrastructure_detected(tmp_path: Path):
    write(tmp_path / "Dockerfile", "FROM python:3.12-slim\n")
    write(tmp_path / "docker-compose.yml", "services: {}\n")
    write(tmp_path / "requirements.txt", "fastapi==0.115.0\n")
    inventory = RepositoryScanner().scan(tmp_path)
    assert "Dockerfile" in inventory.dockerfiles
    assert "docker-compose.yml" in inventory.compose_files
    assert inventory.has_existing_infrastructure is True


def test_generated_dockerfiles_are_not_existing_infrastructure(tmp_path: Path):
    write(tmp_path / "Dockerfile.autodock.app", "FROM python:3.12-slim\n")
    write(tmp_path / "requirements.txt", "fastapi==0.115.0\n")
    inventory = RepositoryScanner().scan(tmp_path)
    assert inventory.dockerfiles == []
    assert inventory.has_existing_infrastructure is False


def test_excluded_directories_are_not_scanned(tmp_path: Path):
    write(tmp_path / "node_modules" / "pkg" / "package.json", '{"dependencies":{"express":"1"}}')
    write(tmp_path / "requirements.txt", "fastapi==0.115.0\n")
    write(tmp_path / "main.py", "print('hi')\n")
    inventory = RepositoryScanner().scan(tmp_path)
    assert all("node_modules" not in d for d in inventory.dependencies)
    assert "Express" not in inventory.frameworks


def test_scan_limit_enforced(tmp_path: Path):
    for i in range(5):
        write(tmp_path / f"file{i}.py", "x = 1\n")
    with pytest.raises(RuntimeError):
        RepositoryScanner(max_files=2).scan(tmp_path)
