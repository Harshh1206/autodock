# Sample Architecture Report — sample-project

This summarizes the machine-readable plan in
`examples/generated-infrastructure/architecture-plan.json`.

## Detected stack

- Language: Python
- Framework: FastAPI
- Entry point: `main.py`
- Database client: PostgreSQL (`psycopg2-binary`)
- Existing infrastructure: none (before generation)

## Planned services

| Service | Kind | Image | Ports | Depends on | Persistent volume |
| --- | --- | --- | --- | --- | --- |
| sample-project | app | `python:3.12-slim` | 8000 → 8000 | postgres | none |
| postgres | database | `postgres:16-alpine` | 5432 (internal) | — | `sample-project-postgres-data` |

## Why each container exists

- **sample-project**: isolates the FastAPI runtime and its Python dependencies.
  It is the only service that publishes a host port.
- **postgres**: the code depends on a PostgreSQL client; the database port stays
  on the private bridge network and data is persisted in a named volume.

## Communication

- Both services join `sample-project-net` (bridge, internal).
- The app receives `DATABASE_URL` referencing `postgres:5432` via environment
  variables; credentials are placeholders.

## Persistence

- `sample-project-postgres-data` → `/var/lib/postgresql/data`.

## Health and ordering

- App health check probes TCP port 8000 inside the container.
- PostgreSQL uses `pg_isready`.
- The app waits for `postgres` with `condition: service_healthy`.

## Risks

- Application port 8000 is published on all host interfaces.
- Data-store usage is inferred from the client library and should be confirmed.
- Placeholder credentials must be replaced before production.
- No resource sizing was measured; limits are conservative defaults.

## Uncertainties

- Whether PostgreSQL is required at runtime for every code path.
