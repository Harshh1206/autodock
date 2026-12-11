"""Static repository scanner.

Produces a structured inventory of languages, frameworks, manifests, services,
data stores and existing infrastructure. It is deliberately conservative:
detection is dependency/evidence based, uncertainty is recorded explicitly, and
secret-bearing files (.env, keys) are listed but never read.
"""

from __future__ import annotations

import json
import os
import re
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from ..models import DetectedService, RepositoryInventory, ServiceKind
from ..utils import dedupe, read_text_safe, slugify

EXCLUDED_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "venv", ".venv", "env", "__pycache__",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", "dist", "build", "target",
    ".next", ".nuxt", "out", "coverage", ".idea", ".vscode", "vendor", "obj",
    ".gradle", ".terraform", "site-packages", "bin", "Pods",
    "autodock-out", ".autodock",
}

SECRET_FILE_PATTERNS = (
    re.compile(r"^\.env(\..+)?$"),
    re.compile(r".+\.(pem|key|p12|pfx|jks|keystore)$", re.I),
    re.compile(r"^(id_rsa|id_dsa|id_ecdsa)$"),
)

LANGUAGE_BY_EXT = {
    ".py": "Python", ".pyi": "Python",
    ".js": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript",
    ".jsx": "JavaScript", ".ts": "TypeScript", ".tsx": "TypeScript",
    ".java": "Java", ".kt": "Kotlin", ".go": "Go", ".rb": "Ruby",
    ".php": "PHP", ".cs": "C#", ".rs": "Rust", ".c": "C", ".cpp": "C++",
}

PY_FRAMEWORKS = {"fastapi": "FastAPI", "flask": "Flask", "django": "Django"}
NODE_FRAMEWORKS = {
    "next": "Next.js", "react": "React", "express": "Express",
    "@nestjs/core": "NestJS", "vue": "Vue", "nuxt": "Nuxt",
    "@angular/core": "Angular", "svelte": "Svelte", "fastify": "Fastify",
    "vite": "Vite", "@vitejs/plugin-react": "Vite",
    "@vitejs/plugin-vue": "Vite", "@sveltejs/vite-plugin-svelte": "Vite",
}
JAVA_FRAMEWORKS = {"spring-boot": "Spring Boot", "spring-boot-starter-web": "Spring Boot"}

DB_TOKENS = {
    "postgresql": ["psycopg2", "psycopg", "asyncpg", "postgres", "postgresql", "pg"],
    "mysql": ["pymysql", "mysqlclient", "mysql-connector", "mysql2", "mysql"],
    "mongodb": ["pymongo", "motor", "mongoose", "mongodb", "mongo"],
    "sqlite": ["sqlite3", "aiosqlite", "sqlite", "better-sqlite3"],
}
CACHE_TOKENS = {"redis": ["redis", "aioredis", "ioredis", "redis-py"]}
BROKER_TOKENS = {
    "rabbitmq": ["pika", "amqplib", "rabbitmq", "amqp"],
    "kafka": ["kafka-python", "confluent-kafka", "kafkajs", "kafka"],
    "nats": ["nats"],
}

DEFAULT_PORTS = {
    "FastAPI": 8000, "Flask": 5000, "Django": 8000, "Spring Boot": 8080,
    "Next.js": 3000, "React": 3000, "Express": 3000, "NestJS": 3000,
    "Vue": 5173, "Nuxt": 3000, "Angular": 4200, "Svelte": 5173,
    "Fastify": 3000, "Vite": 5173,
}

MANIFEST_NAMES = {
    "requirements.txt", "pyproject.toml", "Pipfile", "setup.py", "setup.cfg",
    "package.json", "pom.xml", "build.gradle", "build.gradle.kts",
    "composer.json", "go.mod", "Cargo.toml",
}

COMPOSE_NAMES = {
    "docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml",
}

ENTRY_CANDIDATES = {
    "main.py", "app.py", "wsgi.py", "asgi.py", "manage.py", "server.py", "run.py",
    "index.js", "server.js", "app.js", "main.js", "index.ts", "server.ts",
    "main.ts", "app.ts",
}


def _norm_dep(name: str) -> str:
    name = name.strip().lower()
    name = re.split(r"[<>=~!;\[\] ]", name, maxsplit=1)[0]
    return name.strip()


def _dep_matches(dep: str, needle: str) -> bool:
    dep = _norm_dep(dep)
    needle = needle.lower()
    if dep == needle:
        return True
    if needle in {"pg", "redis", "mysql", "mongo", "kafka", "nats"}:
        return False
    return dep.startswith(needle + "-") or dep.startswith(needle + "_")


def _detect_in_deps(deps: Iterable[str], mapping: Dict[str, str]) -> List[str]:
    found = []
    for dep in deps:
        for token, label in mapping.items():
            if _dep_matches(dep, token):
                found.append(label)
    return dedupe(found)


class RepositoryScanner:
    def __init__(self, max_files: int = 20000) -> None:
        self.max_files = max_files

    def scan(self, root: Path | str) -> RepositoryInventory:
        root_path = Path(root).expanduser().resolve()
        if not root_path.exists():
            raise FileNotFoundError(f"Repository path does not exist: {root_path}")
        if not root_path.is_dir():
            raise NotADirectoryError(f"Repository path is not a directory: {root_path}")

        project_name = root_path.name or "project"
        inventory = RepositoryInventory(root=str(root_path), project_name=project_name)

        languages: Counter = Counter()
        dependencies: Dict[str, List[str]] = {}
        services: List[DetectedService] = []
        package_managers: List[str] = []
        uncertainties: List[str] = []
        warnings: List[str] = []
        env_files: List[str] = []
        secret_files: List[str] = []

        files_scanned = 0
        app_manifests: List[Tuple[Path, List[str]]] = []

        for current, dirnames, filenames in os.walk(root_path, followlinks=False):
            current_path = Path(current)
            dirnames[:] = sorted(
                d for d in dirnames
                if d not in EXCLUDED_DIRS and not d.startswith(".")
            )
            rel_dir = current_path.relative_to(root_path)

            for filename in sorted(filenames):
                file_path = current_path / filename
                if file_path.is_symlink():
                    warnings.append(f"Skipped symlink: {file_path.relative_to(root_path)}")
                    continue
                rel = str((rel_dir / filename) if str(rel_dir) != "." else Path(filename))
                rel = rel.replace(os.sep, "/")

                if filename.startswith(".env"):
                    env_files.append(rel)

                if self._is_secret_file(filename):
                    secret_files.append(rel)
                    continue

                files_scanned += 1
                if files_scanned > self.max_files:
                    raise RuntimeError(
                        f"Repository exceeds scan limit of {self.max_files} files; "
                        "narrow the target or raise max_files."
                    )

                ext = file_path.suffix.lower()
                if ext in LANGUAGE_BY_EXT:
                    languages[LANGUAGE_BY_EXT[ext]] += 1

                if filename in MANIFEST_NAMES:
                    inventory.manifests.append(rel)
                    parser = self._parser_for(filename)
                    deps = parser(file_path) if parser else []
                    if deps:
                        dependencies[rel] = deps
                    manager = self._package_manager(filename)
                    if manager:
                        package_managers.append(manager)
                    if filename in {"package.json", "pyproject.toml", "requirements.txt", "pom.xml", "build.gradle", "build.gradle.kts"}:
                        app_manifests.append((current_path, deps))
                    if parser is None:
                        uncertainties.append(f"Manifest {rel} was detected but not parsed.")

                if self._is_dockerfile(filename) and not filename.lower().startswith("dockerfile.autodock."):
                    inventory.dockerfiles.append(rel)
                if filename in COMPOSE_NAMES:
                    inventory.compose_files.append(rel)
                if filename in {"Pipfile.lock", "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock"}:
                    manager = self._lockfile_manager(filename)
                    if manager:
                        package_managers.append(manager)

        all_deps = dedupe(d for deps in dependencies.values() for d in deps)

        inventory.languages = dict(languages.most_common())
        inventory.package_managers = dedupe(package_managers)
        inventory.dependencies = dependencies
        inventory.env_files = dedupe(env_files)
        inventory.dockerfiles = dedupe(inventory.dockerfiles)
        inventory.compose_files = dedupe(inventory.compose_files)
        inventory.frameworks = dedupe(
            _detect_in_deps(all_deps, PY_FRAMEWORKS)
            + _detect_in_deps(all_deps, NODE_FRAMEWORKS)
            + _detect_in_deps(all_deps, JAVA_FRAMEWORKS)
        )
        inventory.databases = self._detect_datastores(all_deps, DB_TOKENS)
        inventory.caches = self._detect_datastores(all_deps, CACHE_TOKENS)
        inventory.brokers = self._detect_datastores(all_deps, BROKER_TOKENS)
        # File/import-based datastore evidence (e.g. stdlib sqlite3, *.db files).
        file_db_evidence = self._detect_db_evidence_from_files(root_path)
        for db in file_db_evidence:
            if db not in inventory.databases:
                inventory.databases.append(db)
        inventory.databases = dedupe(inventory.databases)
        inventory.has_existing_infrastructure = bool(
            inventory.dockerfiles or inventory.compose_files
        )

        services = self._build_services(root_path, app_manifests, all_deps)
        inventory.services = services
        inventory.entry_points = dedupe(
            ep for svc in services if svc.entry_point for ep in [svc.entry_point]
        )

        if not inventory.manifests:
            uncertainties.append(
                "No dependency manifest was found; the technology stack is uncertain."
            )
        if not services:
            uncertainties.append(
                "No application service could be inferred; container boundaries are unknown."
            )
        if inventory.databases or inventory.caches or inventory.brokers:
            uncertainties.append(
                "Data-store dependencies were detected from client libraries; "
                "confirm whether they are required at runtime."
            )
        for svc in services:
            if not svc.entry_point:
                uncertainties.append(
                    f"Entry point for service '{svc.name}' was not found; start command is a best guess."
                )
        if secret_files:
            warnings.append(
                "Secret-bearing files were present but not read: " + ", ".join(sorted(secret_files))
            )

        inventory.files_scanned = files_scanned
        inventory.uncertainties = dedupe(uncertainties)
        inventory.warnings = dedupe(warnings)
        return inventory

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _is_secret_file(filename: str) -> bool:
        if filename in {".env.example", ".env.sample", ".env.template", ".env.dist"}:
            return False
        return any(p.match(filename) for p in SECRET_FILE_PATTERNS)

    @staticmethod
    def _is_dockerfile(filename: str) -> bool:
        lowered = filename.lower()
        return (
            lowered == "dockerfile"
            or lowered.startswith("dockerfile.")
            or lowered.endswith(".dockerfile")
        )

    @staticmethod
    def _package_manager(filename: str) -> Optional[str]:
        return {
            "requirements.txt": "pip", "pyproject.toml": "poetry/pip",
            "Pipfile": "pipenv", "setup.py": "pip", "setup.cfg": "pip",
            "package.json": "npm", "pom.xml": "maven",
            "build.gradle": "gradle", "build.gradle.kts": "gradle",
            "composer.json": "composer", "go.mod": "go", "Cargo.toml": "cargo",
        }.get(filename)

    @staticmethod
    def _lockfile_manager(filename: str) -> Optional[str]:
        return {
            "package-lock.json": "npm", "yarn.lock": "yarn",
            "pnpm-lock.yaml": "pnpm", "poetry.lock": "poetry",
            "Pipfile.lock": "pipenv",
        }.get(filename)

    def _parser_for(self, filename: str):
        return {
            "package.json": self._parse_package_json,
            "pyproject.toml": self._parse_pyproject,
            "requirements.txt": self._parse_requirements,
            "Pipfile": self._parse_pipfile,
            "pom.xml": self._parse_pom,
            "build.gradle": self._parse_gradle,
            "build.gradle.kts": self._parse_gradle,
        }.get(filename)

    @staticmethod
    def _parse_package_json(path: Path) -> List[str]:
        text = read_text_safe(path)
        if not text:
            return []
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return []
        deps: List[str] = []
        for key in ("dependencies", "devDependencies", "peerDependencies"):
            section = data.get(key)
            if isinstance(section, dict):
                deps.extend(str(k) for k in section)
        return dedupe(deps)

    @staticmethod
    def _parse_pyproject(path: Path) -> List[str]:
        text = read_text_safe(path)
        if not text:
            return []
        deps: List[str] = []
        try:
            import tomllib
        except ImportError:
            tomllib = None  # type: ignore
        if tomllib is not None:
            try:
                data = tomllib.loads(text)
                project = data.get("project", {})
                deps.extend(str(d) for d in project.get("dependencies", []) or [])
                for group in (project.get("optional-dependencies", {}) or {}).values():
                    deps.extend(str(d) for d in group)
                poetry = data.get("tool", {}).get("poetry", {})
                for section in ("dependencies", "dev-dependencies"):
                    deps.extend(str(k) for k in (poetry.get(section, {}) or {}))
            except (tomllib.TOMLDecodeError, TypeError, AttributeError):
                pass
        if not deps:
            deps = re.findall(r'["\']([A-Za-z0-9_.\-]+)\s*[<>=~!\[]', text)
        return dedupe(deps)

    @staticmethod
    def _parse_requirements(path: Path) -> List[str]:
        text = read_text_safe(path)
        if not text:
            return []
        deps: List[str] = []
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith(("#", "-", "git+", "http")):
                continue
            deps.append(line)
        return dedupe(deps)

    @staticmethod
    def _parse_pipfile(path: Path) -> List[str]:
        text = read_text_safe(path)
        if not text:
            return []
        deps = re.findall(r'^\s*["\']?([A-Za-z0-9_.\-]+)["\']?\s*=', text, re.M)
        return dedupe(deps)

    @staticmethod
    def _parse_pom(path: Path) -> List[str]:
        text = read_text_safe(path)
        if not text:
            return []
        try:
            root = ET.fromstring(text)
        except ET.ParseError:
            return []
        deps: List[str] = []
        for node in root.iter():
            tag = node.tag.rsplit("}", 1)[-1]
            if tag == "artifactId" and node.text:
                deps.append(node.text.strip())
        return dedupe(deps)

    @staticmethod
    def _parse_gradle(path: Path) -> List[str]:
        text = read_text_safe(path)
        if not text:
            return []
        deps = re.findall(
            r"(?:implementation|api|compile|runtimeOnly|testImplementation)\s*[\(\s]['\"]([^'\"]+)['\"]",
            text,
        )
        normalized = []
        for dep in deps:
            parts = dep.split(":")
            normalized.append(parts[1] if len(parts) >= 2 else dep)
        return dedupe(normalized)

    @staticmethod
    def _detect_datastores(deps: Iterable[str], mapping: Dict[str, List[str]]) -> List[str]:
        found = []
        for label, tokens in mapping.items():
            for token in tokens:
                if any(_dep_matches(dep, token) for dep in deps):
                    found.append(label)
                    break
        return dedupe(found)

    @staticmethod
    def _read_package_scripts(directory: Path) -> Dict[str, str]:
        pkg = directory / "package.json"
        text = read_text_safe(pkg)
        if not text:
            return {}
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return {}
        scripts = data.get("scripts")
        if not isinstance(scripts, dict):
            return {}
        return {str(k): str(v) for k, v in scripts.items() if isinstance(v, str)}

    @staticmethod
    def _read_env_example_keys(directory: Path) -> List[str]:
        keys: List[str] = []
        for name in (".env.example", ".env.sample", ".env.template", ".env.dist"):
            text = read_text_safe(directory / name)
            if not text:
                continue
            for line in text.splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key = line.split("=", 1)[0].strip()
                if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key):
                    keys.append(key)
            if keys:
                break
        # also include env keys referenced by Vite config (names only)
        for name in ("vite.config.ts", "vite.config.js", "vite.config.mjs", "vite.config.cjs", "vite.config.mts"):
            txt = read_text_safe(directory / name)
            if not txt:
                continue
            for m in re.finditer(r"process\.env\.([A-Za-z_][A-Za-z0-9_]*)", txt):
                keys.append(m.group(1))
            for m in re.finditer(r"loadEnv\(|VITE_[A-Z0-9_]+", txt):
                pass
        return dedupe(keys)

    def _detect_db_evidence_from_files(self, root: Path) -> List[str]:
        found: List[str] = []
        # Look for common sqlite artifacts and source usage.
        for current, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = [d for d in dirnames if d not in EXCLUDED_DIRS and not d.startswith('.')]
            for filename in filenames:
                lower = filename.lower()
                if lower.endswith(('.db', '.sqlite', '.sqlite3')):
                    found.append('sqlite')
                if lower.endswith('.py'):
                    text = read_text_safe(Path(current) / filename)
                    if text and re.search(r"\bimport\s+sqlite3\b|\bfrom\s+sqlite3\b|sqlite:///", text):
                        found.append('sqlite')
                if found:
                    # keep scanning? no, enough
                    if 'sqlite' in found:
                        return dedupe(found)
        return dedupe(found)

    def _detect_port(self, directory: Path, language: str, framework: Optional[str]) -> Tuple[int, Optional[str]]:
        # Config-driven port detection (do not guess when explicit config exists).
        if language.startswith("JavaScript"):
            port = self._port_from_vite_config(directory)
            if port is not None:
                return port, f"port {port} from Vite config"
            port = self._port_from_package_json(directory)
            if port is not None:
                return port, f"port {port} from package.json scripts"
        elif language == "Python":
            port = self._port_from_python_sources(directory, framework)
            if port is not None:
                return port, f"port {port} from Python source/config"
        elif language == "Java":
            port = self._port_from_java_config(directory)
            if port is not None:
                return port, f"port {port} from Java application config"
        default = DEFAULT_PORTS.get(framework or "", 8000 if language == "Python" else 8080 if language == "Java" else 3000)
        return default, f"port {default} from framework default ({framework or language})"

    @staticmethod
    def _port_from_vite_config(directory: Path) -> Optional[int]:
        for name in ("vite.config.ts", "vite.config.js", "vite.config.mjs", "vite.config.cjs", "vite.config.mts"):
            path = directory / name
            txt = read_text_safe(path)
            if not txt:
                continue
            m = re.search(r"server\s*:\s*\{[^{}]*?\bport\s*:\s*(\d{2,5})", txt, re.S)
            if not m:
                m = re.search(r"\bport\s*:\s*(\d{2,5})", txt)
            if m:
                port = int(m.group(1))
                if 1 <= port <= 65535:
                    return port
        return None

    @staticmethod
    def _port_from_package_json(directory: Path) -> Optional[int]:
        pkg = directory / "package.json"
        text = read_text_safe(pkg)
        if not text:
            return None
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return None
        scripts = data.get("scripts") if isinstance(data.get("scripts"), dict) else {}
        for key in ("dev", "start", "serve", "preview"):
            script = scripts.get(key)
            if not isinstance(script, str):
                continue
            m = re.search(r"(?:--port|-p)\s*[= ]\s*(\d{2,5})", script)
            if m:
                port = int(m.group(1))
                if 1 <= port <= 65535:
                    return port
        return None

    @staticmethod
    def _port_from_python_sources(directory: Path, framework: Optional[str]) -> Optional[int]:
        # Respect explicit uvicorn/runserver port in common entry files.
        for name in ("main.py", "app.py", "asgi.py", "wsgi.py", "run.py", "server.py", "manage.py"):
            text = read_text_safe(directory / name)
            if not text:
                continue
            m = re.search(r"port\s*=\s*(\d{2,5})", text)
            if m:
                port = int(m.group(1))
                if 1 <= port <= 65535:
                    return port
            m = re.search(r"--port\s+(\d{2,5})", text)
            if m:
                port = int(m.group(1))
                if 1 <= port <= 65535:
                    return port
        return None

    @staticmethod
    def _port_from_java_config(directory: Path) -> Optional[int]:
        for rel in ("src/main/resources/application.properties", "src/main/resources/application.yml", "src/main/resources/application.yaml"):
            text = read_text_safe(directory / rel)
            if not text:
                continue
            m = re.search(r"server\.port\s*[:=]\s*(\d{2,5})", text)
            if m:
                port = int(m.group(1))
                if 1 <= port <= 65535:
                    return port
        return None

    def _build_services(
        self,
        root: Path,
        app_manifests: List[Tuple[Path, List[str]]],
        all_deps: List[str],
    ) -> List[DetectedService]:
        services: List[DetectedService] = []
        seen: Set[str] = set()

        for directory, deps in app_manifests:
            dep_set = dedupe(deps) if deps else list(all_deps)
            language, framework = self._classify(directory, dep_set)
            if language is None:
                continue
            rel_dir = directory.relative_to(root)
            base_name = root.name if str(rel_dir) == "." else directory.name
            name = slugify(base_name)
            if name in seen:
                suffix = slugify(str(rel_dir).replace(os.sep, "-")) or name
                name = suffix
            if name in seen:
                continue
            seen.add(name)

            entry = self._find_entry_point(directory, language, framework)
            port, port_evidence = self._detect_port(directory, language, framework)
            scripts = self._read_package_scripts(directory) if language.startswith("JavaScript") else {}
            env_keys = self._read_env_example_keys(directory)
            evidence = [f"manifest in {str(rel_dir).replace(os.sep, '/')}"]
            if framework:
                evidence.append(f"framework dependency: {framework}")
            if port_evidence:
                evidence.append(port_evidence)
            if scripts:
                evidence.append(f"npm scripts: {', '.join(sorted(scripts.keys()))}")
            confidence = "high" if framework and entry else ("medium" if framework or entry else "low")
            services.append(
                DetectedService(
                    name=name,
                    kind=ServiceKind.APP,
                    language=language,
                    framework=framework,
                    path="." if str(rel_dir) == "." else str(rel_dir).replace(os.sep, "/"),
                    entry_point=entry,
                    port=port,
                    dependencies=dep_set,
                    confidence=confidence,
                    evidence=evidence,
                    scripts=scripts,
                    env_keys=env_keys,
                )
            )
        return services

    @staticmethod
    def _classify(directory: Path, deps: List[str]) -> Tuple[Optional[str], Optional[str]]:
        py_markers = {"pyproject.toml", "requirements.txt", "setup.py", "Pipfile", "manage.py"}
        node_markers = {"package.json"}
        java_markers = {"pom.xml", "build.gradle", "build.gradle.kts"}
        if any((directory / m).exists() for m in java_markers):
            framework = (_detect_in_deps(deps, JAVA_FRAMEWORKS) or [None])[0]
            return ("Java", framework)
        if any((directory / m).exists() for m in node_markers):
            framework = RepositoryScanner._classify_node_framework(directory, deps)
            return ("JavaScript/TypeScript", framework)
        if any((directory / m).exists() for m in py_markers):
            framework = (_detect_in_deps(deps, PY_FRAMEWORKS) or [None])[0]
            return ("Python", framework)
        return (None, None)

    @staticmethod
    def _classify_node_framework(directory: Path, deps: List[str]) -> Optional[str]:
        found = _detect_in_deps(deps, NODE_FRAMEWORKS)
        # Prefer explicit bundler/runtime signals over generic UI libs.
        priority = ["Next.js", "Nuxt", "Vite", "Angular", "NestJS", "Express", "Fastify", "Svelte", "Vue", "React"]
        for name in priority:
            if name in found:
                # If Vite is present alongside React/Vue/Svelte, report Vite as framework hint
                # but preserve the UI lib via evidence; we keep Vite when it's the actual bundler.
                if name == "React" and "Vite" in found and RepositoryScanner._has_vite_config(directory):
                    return "Vite+React"
                if name == "Vue" and "Vite" in found and RepositoryScanner._has_vite_config(directory):
                    return "Vite+Vue"
                if name == "Svelte" and "Vite" in found and RepositoryScanner._has_vite_config(directory):
                    return "Vite+Svelte"
                return name
        # Config-only Vite detection
        if RepositoryScanner._has_vite_config(directory):
            return "Vite"
        return found[0] if found else None

    @staticmethod
    def _has_vite_config(directory: Path) -> bool:
        return any((directory / n).exists() for n in ("vite.config.ts", "vite.config.js", "vite.config.mjs", "vite.config.cjs", "vite.config.mts"))

    @staticmethod
    def _find_entry_point(directory: Path, language: str, framework: Optional[str]) -> Optional[str]:
        if language == "Python":
            for candidate in ("main.py", "app.py", "asgi.py", "wsgi.py", "manage.py", "server.py", "run.py"):
                if (directory / candidate).exists():
                    return candidate
        elif language == "JavaScript/TypeScript":
            pkg = directory / "package.json"
            if pkg.exists():
                try:
                    data = json.loads(pkg.read_text(encoding="utf-8"))
                    main = data.get("main")
                    if isinstance(main, str) and (directory / main).exists():
                        return main
                except (json.JSONDecodeError, OSError):
                    pass
            for candidate in ("src/main.tsx", "src/main.ts", "src/main.jsx", "src/main.js",
                              "src/index.tsx", "src/index.ts", "src/index.jsx", "src/index.js",
                              "index.ts", "index.js", "server.ts", "server.js", "app.ts", "app.js"):
                if (directory / candidate).exists():
                    return candidate
        elif language == "Java":
            java_root = directory / "src" / "main" / "java"
            if java_root.exists():
                for count, path in enumerate(java_root.rglob("*.java")):
                    if count > 300:
                        break
                    text = read_text_safe(path)
                    if text and ("@SpringBootApplication" in text or "public static void main" in text):
                        return str(path.relative_to(directory)).replace(os.sep, "/")
        return None
