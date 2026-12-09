# Architecture Reference

AutoDOCK separates *discovery*, *design* and *implementation* so a plan can be
reviewed before anything is built.

## Scanning heuristics

- Languages are counted from source extensions, excluding build artifacts,
  virtualenvs, `node_modules`, VCS data and `autodock-out`.
- Manifests are parsed: `package.json`, `pyproject.toml`, `requirements.txt`,
  `Pipfile`, `pom.xml`, `build.gradle(.kts)`.
- Frameworks are inferred from dependency names (e.g. `fastapi`, `flask`,
  `django`, `next`, `react`, `@nestjs/core`, `spring-boot-*`).
- Data stores are inferred from client libraries (`psycopg2`, `asyncpg`,
  `pymongo`, `mongoose`, `redis`, `pika`, `kafka-python`, …).
- Entry points are found by conventional filenames, `package.json#main`, and
  `@SpringBootApplication`/`main` in Java sources.
- Secret-bearing files (`.env`, keys, keystores) are **listed but never read**.

Detection is evidence-based and records `uncertainties` instead of guessing
silently.

## Plan construction

1. One application container per detected deployable (manifest directory).
2. Data-store containers only for detected client libraries.
3. A private bridge network; only application ports are published.
4. Named volumes for persistent data (databases/caches/brokers).
5. Health checks on every long-running service.
6. `depends_on` uses `condition: service_healthy` when a dependency has a
   health check, else `service_started`.
7. Resource limits (`deploy.resources.limits`) on all services.
8. Environment variables reference placeholders such as
   `${POSTGRES_PASSWORD:-change-me}`; nothing is hardcoded.

Each planned service documents its responsibility, rationale and security
notes, plus project-level risks.

## Base images

| Stack | Build image | Runtime image |
| --- | --- | --- |
| Python | `python:3.12-slim` | `python:3.12-slim` |
| Node | `node:20-alpine` | `node:20-alpine` |
| Java (Maven) | `maven:3.9-eclipse-temurin-21` | `eclipse-temurin:21-jre` |
| Java (Gradle) | `gradle:8.7-jdk21` | `eclipse-temurin:21-jre` |

Data stores use maintained pinned tags (`postgres:16-alpine`, `redis:7-alpine`,
`mysql:8.0`, `mongo:7`, `rabbitmq:3.13-management-alpine`, `bitnami/kafka:3.7`,
`nats:2.10-alpine`).

## Multi-service and monorepos

Every manifest directory becomes a candidate app service. If the same directory
name appears twice, a path-derived suffix is used. When several app services are
detected, the plan notes that independence should be confirmed rather than
assuming a single deployable.

## Startup ordering

Ordering follows `depends_on` plus health checks. App services wait for their
data stores to become healthy. AutoDOCK does not implement application-level
retry logic; the application should tolerate brief dependency unavailability.

## Data persistence

- Databases/caches/brokers get `<project>-<service>-data` named volumes.
- App containers get no persistent volume by default.
- AutoDOCK never deletes volumes; that requires explicit approval and is never
  part of automated recovery.
