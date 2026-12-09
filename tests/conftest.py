from __future__ import annotations

from pathlib import Path

import pytest


def write(path: Path, content: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


@pytest.fixture
def python_repo(tmp_path: Path) -> Path:
    write(
        tmp_path / "requirements.txt",
        "fastapi==0.115.0\nuvicorn==0.30.6\npsycopg2-binary==2.9.9\nredis==5.0.8\n",
    )
    write(
        tmp_path / "main.py",
        "from fastapi import FastAPI\napp = FastAPI()\n@app.get('/')\ndef root():\n    return {'ok': True}\n",
    )
    write(tmp_path / ".env", "DATABASE_PASSWORD=super-secret-value\n")
    return tmp_path


@pytest.fixture
def node_repo(tmp_path: Path) -> Path:
    write(
        tmp_path / "package.json",
        '{"name":"web","main":"src/index.js","dependencies":{"next":"14.0.0","react":"18.0.0"},'
        '"scripts":{"build":"next build","start":"next start"}}',
    )
    write(tmp_path / "src" / "index.js", "console.log('hi')\n")
    return tmp_path


@pytest.fixture
def java_repo(tmp_path: Path) -> Path:
    write(
        tmp_path / "pom.xml",
        """<project><modelVersion>4.0.0</modelVersion>
        <artifactId>demo</artifactId>
        <dependencies><dependency>
          <groupId>org.springframework.boot</groupId>
          <artifactId>spring-boot-starter-web</artifactId>
        </dependency></dependencies></project>""",
    )
    write(
        tmp_path / "src" / "main" / "java" / "com" / "example" / "App.java",
        "package com.example;\n@SpringBootApplication\npublic class App { public static void main(String[] a) {} }\n",
    )
    return tmp_path
