"""Turn a repository inventory into a reviewable container architecture plan.

The planner explains *why* each container exists, how services communicate,
what data persists and which risks remain. It never assumes that every detected
dependency needs its own container: data stores are only planned when their
client libraries are actually detected, and each decision is documented.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from ..models import (
    ArchitecturePlan,
    HealthCheckSpec,
    PortMapping,
    RepositoryInventory,
    ServiceKind,
    ServicePlan,
)
from ..utils import dedupe, slugify

BASE_IMAGES = {
    "Python": "python:3.12-slim",
    "JavaScript/TypeScript": "node:20-alpine",
    "Java": "eclipse-temurin:21-jre",
}

DATASTORE_IMAGES = {
    "postgresql": ("postgres", "postgres:16-alpine"),
    "mysql": ("mysql", "mysql:8.0"),
    "mongodb": ("mongodb", "mongo:7"),
    "redis": ("redis", "redis:7-alpine"),
    "rabbitmq": ("rabbitmq", "rabbitmq:3.13-management-alpine"),
    "kafka": ("kafka", "bitnami/kafka:3.7"),
    "nats": ("nats", "nats:2.10-alpine"),
}


class ArchitecturePlanner:
    def plan(self, inventory: RepositoryInventory) -> ArchitecturePlan:
        project = slugify(inventory.project_name)
        plan = ArchitecturePlan(
            project_name=project,
            networks={f"{project}-net": {"driver": "bridge"}},
            source_inventory=inventory.to_dict(),
        )

        services: List[ServicePlan] = []
        datastore_names: List[str] = []

        for detected in inventory.services:
            services.append(self._app_service(detected, project))

        if inventory.databases:
            for db in inventory.databases:
                svc = self._datastore_service(db, project, ServiceKind.DATABASE)
                if svc:
                    services.append(svc)
                    datastore_names.append(svc.name)
        if inventory.caches:
            for cache in inventory.caches:
                svc = self._datastore_service(cache, project, ServiceKind.CACHE)
                if svc:
                    services.append(svc)
                    datastore_names.append(svc.name)
        if inventory.brokers:
            for broker in inventory.brokers:
                svc = self._datastore_service(broker, project, ServiceKind.BROKER)
                if svc:
                    services.append(svc)
                    datastore_names.append(svc.name)

        # Wire app services to detected data stores.
        for svc in services:
            if svc.kind != ServiceKind.APP:
                continue
            for dep_name in datastore_names:
                if dep_name not in svc.depends_on:
                    svc.depends_on.append(dep_name)
            self._inject_data_env(svc, services)
        self._inject_service_urls(services, inventory)

        for svc in services:
            default_net = f"{project}-net"
            if default_net not in svc.networks:
                svc.networks.append(default_net)

        for svc in services:
            if svc.kind in {ServiceKind.DATABASE, ServiceKind.CACHE, ServiceKind.BROKER}:
                volume = f"{project}-{svc.name}-data"
                plan.volumes[volume] = {"driver": "local"}
                svc.volumes = [f"{volume}:{self._data_path(svc.name)}"]

        # Embedded SQLite: persist DB file via a bind/volume mount when detected.
        if "sqlite" in (inventory.databases or []):
            for svc in services:
                if svc.kind != ServiceKind.APP:
                    continue
                # Conservative default: mount /app/data for sqlite-backed apps that use local files.
                volume = f"{project}-{svc.name}-sqlite"
                plan.volumes.setdefault(volume, {"driver": "local"})
                mount = f"{volume}:/app/data"
                if mount not in svc.volumes:
                    svc.volumes.append(mount)
                svc.environment.setdefault("SQLITE_DATA_DIR", "/app/data")
                plan.notes.append(
                    f"SQLite detected for {svc.name}; a named volume is mounted at /app/data for persistence. " 
                    "Ensure the app stores its .db file under /app/data (or adjust the mount). Existing DB files are never deleted."
                )

        plan.services = services
        plan.risks = self._risks(inventory, services)
        plan.notes = self._notes(inventory, services)
        return plan

    # --------------------------------------------------------------- app service
    def _app_service(self, detected, project: str) -> ServicePlan:
        language = detected.language or "Python"
        image = BASE_IMAGES.get(language, "python:3.12-slim")
        framework = detected.framework
        build_context = "." if detected.path == "." else detected.path
        port = detected.port or (8080 if language == "Java" else 3000 if language.startswith("JavaScript") else 8000)
        env: Dict[str, str] = {}
        if language == "Python":
            env["PYTHONUNBUFFERED"] = "1"
            env["PORT"] = str(port)
        elif language.startswith("JavaScript"):
            env["NODE_ENV"] = "production"
            env["PORT"] = str(port)
        elif language == "Java":
            env["SERVER_PORT"] = str(port)
            env["JAVA_OPTS"] = "-XX:MaxRAMPercentage=75"

        healthcheck = self._app_healthcheck(language, port)
        if language == "Python":
            command = self._python_command(detected)
        elif language.startswith("JavaScript"):
            command = self._node_command(detected)
        elif language == "Java":
            command = "java $JAVA_OPTS -jar app.jar"
        else:
            command = None

        return ServicePlan(
            name=detected.name,
            kind=ServiceKind.APP,
            responsibility=(
                f"Runs the {framework or language} application in {detected.path}/ "
                f"and serves traffic on container port {port}."
            ),
            image=image,
            language=language,
            framework=framework,
            build_context=build_context,
            dockerfile="Dockerfile",
            ports=[PortMapping(container_port=port, host_port=port)],
            environment=env,
            healthcheck=healthcheck,
            command=command,
            restart="unless-stopped",
            user="app",
            networks=[f"{project}-net"],
            resource_limits={"cpus": "1.0", "memory": "512M"},
            rationale=(
                f"A dedicated {language} runtime container isolates the application and its "
                "dependencies. It is the only service that may publish an HTTP port."
            ),
            security_notes=[
                "Application runs as a non-root user.",
                "Only the application port is published to the host.",
            ],
        )

    @staticmethod
    def _python_command(detected) -> Optional[str]:
        if detected.framework in {"FastAPI"}:
            entry = detected.entry_point or "main.py"
            module = entry[:-3].replace("/", ".") if entry.endswith(".py") else "main"
            return f"uvicorn {module}:app --host 0.0.0.0 --port {detected.port or 8000}"
        if detected.framework == "Django":
            return f"python manage.py runserver 0.0.0.0:{detected.port or 8000}"
        if detected.framework == "Flask":
            entry = detected.entry_point or "app.py"
            return f"python {entry}"
        if detected.entry_point:
            return f"python {detected.entry_point}"
        return None

    @staticmethod
    def _node_command(detected) -> Optional[str]:
        framework = (detected.framework or "")
        scripts = getattr(detected, "scripts", None) or {}
        # Vite/bundler projects: prefer explicit scripts.
        if framework.startswith("Vite") or "vite" in {k.lower() for k in scripts}:
            # Inside a container we must bind to 0.0.0.0 and the configured port.
            port = detected.port or 5173
            if "dev" in scripts:
                return f"npm run dev -- --host 0.0.0.0 --port {port}"
            if "preview" in scripts:
                return f"npm run preview -- --host 0.0.0.0 --port {port}"
            # Fall back to start only if it exists.
            if "start" in scripts:
                return f"npm run start -- --host 0.0.0.0 --port {port}"
        if framework == "Next.js":
            if "start" in scripts:
                return "npm run start"
            if "dev" in scripts:
                return f"npm run dev -- --hostname 0.0.0.0 --port {detected.port or 3000}"
        # Generic: honor actual scripts instead of guessing.
        if "start" in scripts:
            return "npm start"
        if detected.entry_point:
            return f"node {detected.entry_point}"
        if "dev" in scripts:
            port = detected.port or 3000
            return f"npm run dev -- --host 0.0.0.0 --port {port}"
        # No safe runnable command found.
        return None

    def _inject_data_env(self, svc: ServicePlan, services: List[ServicePlan]) -> None:
        for dep in list(svc.depends_on):
            store = next((s for s in services if s.name == dep), None)
            if store is None:
                continue
            if dep == "postgres":
                svc.environment.setdefault(
                    "DATABASE_URL",
                    "postgresql://${POSTGRES_USER:-autodock}:${POSTGRES_PASSWORD:-change-me}@postgres:5432/${POSTGRES_DB:-autodock}",
                )
            elif dep == "mysql":
                svc.environment.setdefault(
                    "DATABASE_URL",
                    "mysql://${MYSQL_USER:-autodock}:${MYSQL_PASSWORD:-change-me}@mysql:3306/${MYSQL_DATABASE:-autodock}",
                )
            elif dep == "mongodb":
                svc.environment.setdefault(
                    "MONGODB_URI", "mongodb://mongodb:27017/${MONGO_DATABASE:-autodock}"
                )
            elif dep == "redis":
                svc.environment.setdefault("REDIS_URL", "redis://redis:6379/0")
            elif dep == "rabbitmq":
                svc.environment.setdefault(
                    "AMQP_URL", "amqp://${RABBITMQ_DEFAULT_USER:-autodock}:${RABBITMQ_DEFAULT_PASS:-change-me}@rabbitmq:5672/"
                )
            elif dep == "kafka":
                svc.environment.setdefault("KAFKA_BROKERS", "kafka:9092")

    def _inject_service_urls(self, services: List[ServicePlan], inventory: RepositoryInventory) -> None:
        # Generic: when a frontend has env keys that look like backend/api base URLs,
        # wire them to the detected backend service on the internal Docker network.
        app_services = [s for s in services if s.kind == ServiceKind.APP]
        if len(app_services) < 2:
            return
        # pick a backend candidate
        backend = None
        for s in app_services:
            if (s.language or "").lower() == "python" or (s.framework or "") in {"FastAPI","Flask","Django"}:
                backend = s
                break
        if backend is None:
            backend = app_services[0]
        backend_port = backend.ports[0].container_port if backend.ports else 8000
        backend_url = f"http://{backend.name}:{backend_port}"
        for svc in app_services:
            if svc is backend:
                continue
            # use detected env keys from inventory
            detected = None
            for inv_svc in (inventory.services or []):
                if inv_svc.name == svc.name:
                    detected = inv_svc
                    break
            env_keys = list(getattr(detected, "env_keys", []) or [])
            for key in env_keys:
                upper = key.upper()
                if any(token in upper for token in ("BACKEND", "API_BASE", "API_URL", "VITE_API")) and "KEY" not in upper:
                    svc.environment.setdefault(key, backend_url)
            # common Vite proxy target name when config uses process.env.VITE_BACKEND_TARGET
            if (svc.framework or "").startswith("Vite"):
                svc.environment.setdefault("VITE_BACKEND_TARGET", backend_url)
                # also expose host for dev servers
                svc.environment.setdefault("HOST", "0.0.0.0")

    # --------------------------------------------------------------- datastores
    def _datastore_service(self, label: str, project: str, kind: ServiceKind) -> Optional[ServicePlan]:
        mapping = DATASTORE_IMAGES.get(label)
        if not mapping:
            return None
        name, image = mapping

        if name == "postgres":
            env = {
                "POSTGRES_USER": "${POSTGRES_USER:-autodock}",
                "POSTGRES_PASSWORD": "${POSTGRES_PASSWORD:-change-me}",
                "POSTGRES_DB": "${POSTGRES_DB:-autodock}",
            }
            health = HealthCheckSpec(["CMD-SHELL", "pg_isready -U ${POSTGRES_USER:-postgres}"])
            port = 5432
        elif name == "mysql":
            env = {
                "MYSQL_ROOT_PASSWORD": "${MYSQL_ROOT_PASSWORD:-change-me}",
                "MYSQL_DATABASE": "${MYSQL_DATABASE:-autodock}",
                "MYSQL_USER": "${MYSQL_USER:-autodock}",
                "MYSQL_PASSWORD": "${MYSQL_PASSWORD:-change-me}",
            }
            health = HealthCheckSpec(["CMD-SHELL", "mysqladmin ping -h 127.0.0.1 --silent"])
            port = 3306
        elif name == "mongodb":
            env = {"MONGO_INITDB_DATABASE": "${MONGO_DATABASE}"}
            health = HealthCheckSpec(
                ["CMD-SHELL", "mongosh --quiet --eval \"db.adminCommand('ping').ok\" | grep 1"]
            )
            port = 27017
        elif name == "redis":
            env = {}
            health = HealthCheckSpec(["CMD-SHELL", "redis-cli ping | grep PONG"])
            port = 6379
        elif name == "rabbitmq":
            env = {
                "RABBITMQ_DEFAULT_USER": "${RABBITMQ_DEFAULT_USER:-autodock}",
                "RABBITMQ_DEFAULT_PASS": "${RABBITMQ_DEFAULT_PASS:-change-me}",
            }
            health = HealthCheckSpec(["CMD-SHELL", "rabbitmq-diagnostics -q ping"])
            port = 5672
        elif name == "kafka":
            env = {}
            health = HealthCheckSpec(["CMD-SHELL", "kafka-topics.sh --bootstrap-server localhost:9092 --list || exit 1"])
            port = 9092
        elif name == "nats":
            env = {}
            health = HealthCheckSpec(["CMD-SHELL", "wget -q -O- http://127.0.0.1:8222/healthz || exit 1"])
            port = 4222
        else:  # pragma: no cover - unreachable
            return None

        label_kind = {
            ServiceKind.DATABASE: "database",
            ServiceKind.CACHE: "cache",
            ServiceKind.BROKER: "message broker",
        }[kind]
        rationale = (
            f"Detected a {label_kind} client in the application dependencies, so a dedicated "
            f"{label} service is planned. Its port stays on the internal network and is not "
            "published to the host."
        )
        dependencies = []
        if name == "kafka":
            dependencies = []

        return ServicePlan(
            name=name,
            kind=kind,
            responsibility=f"Provides the {label} {label_kind} used by the application.",
            image=image,
            ports=[PortMapping(container_port=port, host_port=None)],
            environment=env,
            healthcheck=health,
            depends_on=dependencies,
            restart="unless-stopped",
            networks=[f"{project}-net"],
            resource_limits={"cpus": "1.0", "memory": "1G"},
            rationale=rationale,
            security_notes=[
                "Database port is not published to the host.",
                "Data is stored in a named volume.",
                "Credentials are supplied via environment variables, never hardcoded.",
            ],
            internal=True,
        )

    @staticmethod
    def _data_path(name: str) -> str:
        return {
            "postgres": "/var/lib/postgresql/data",
            "mysql": "/var/lib/mysql",
            "mongodb": "/data/db",
            "redis": "/data",
            "rabbitmq": "/var/lib/rabbitmq",
            "kafka": "/bitnami/kafka",
            "nats": "/data",
        }.get(name, "/data")

    def _app_healthcheck(self, language: str, port: int) -> HealthCheckSpec:
        if language == "Python":
            test = [
                "CMD-SHELL",
                f"python -c \"import socket,sys; sys.exit(0 if socket.create_connection(('127.0.0.1',{port}),3) else 1)\"",
            ]
        elif language.startswith("JavaScript"):
            test = [
                "CMD-SHELL",
                f"node -e \"require('net').connect({port},'127.0.0.1').on('connect',()=>process.exit(0)).on('error',()=>process.exit(1))\"",
            ]
        else:
            test = [
                "CMD-SHELL",
                f"timeout 3 bash -c '</dev/tcp/127.0.0.1/{port}'",
            ]
        return HealthCheckSpec(test=test, start_period="30s")

    # --------------------------------------------------------------- analysis
    def _risks(self, inventory: RepositoryInventory, services: List[ServicePlan]) -> List[str]:
        risks: List[str] = []
        if inventory.has_existing_infrastructure:
            risks.append(
                "Existing Docker infrastructure was detected. Generating or deploying will "
                "require explicit approval before overwriting it."
            )
        if not inventory.services:
            risks.append(
                "No application service could be inferred; generated infrastructure may be incomplete."
            )
        if not inventory.manifests:
            risks.append(
                "No dependency manifest was found; base images and start commands are guesses."
            )
        app_services = [s for s in services if s.kind == ServiceKind.APP]
        for svc in app_services:
            if svc.command is None:
                risks.append(
                    f"Start command for '{svc.name}' is unknown and must be supplied manually."
                )
            if any(p.published for p in svc.ports):
                risks.append(
                    f"Service '{svc.name}' publishes port {svc.ports[0].host_port} on the host."
                )
        if inventory.databases or inventory.caches or inventory.brokers:
            risks.append(
                "Data-store requirements are inferred from client libraries and must be confirmed."
            )
        frontend_only = [
            s.framework for s in inventory.services
            if s.framework in {"React", "Vue", "Angular", "Svelte"}
        ]
        if frontend_only and not any(f in {"Next.js", "Nuxt"} for f in frontend_only):
            risks.append(
                "Frontend framework(s) " + ", ".join(sorted(set(frontend_only)))
                + " may need a static build served by a web server; the generated Node "
                "runtime is a conservative default and should be reviewed."
            )
        if not inventory.dockerfiles:
            risks.append("No pre-existing Dockerfile was found; a generated Dockerfile and a new image build are required.")
        risks.append(
            "Generated credentials are placeholders in .env.example and must be replaced before production use."
        )
        return dedupe(risks)

    def _notes(self, inventory: RepositoryInventory, services: List[ServicePlan]) -> List[str]:
        notes = list(inventory.uncertainties)
        app_names = [s.name for s in services if s.kind == ServiceKind.APP]
        if len(app_names) > 1:
            notes.append(
                "Multiple application services were detected: " + ", ".join(app_names)
                + ". Review whether they are truly independent deployables."
            )
        notes.append(
            "Services communicate over a private bridge network; only application ports are published."
        )
        if inventory.env_files:
            notes.append(
                "Environment files are present but were not read; values must be supplied by the operator."
            )
        return dedupe(notes)

    @staticmethod
    def endpoint_checks(plan: ArchitecturePlan) -> List[Tuple[str, str]]:
        checks: List[Tuple[str, str]] = []
        for svc in plan.services:
            if svc.kind != ServiceKind.APP:
                continue
            for port in svc.ports:
                if port.published:
                    checks.append((svc.name, f"http://127.0.0.1:{port.host_port}/"))
        return checks
