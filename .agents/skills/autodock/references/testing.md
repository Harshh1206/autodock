# Testing Reference

AutoDOCK uses three validation layers plus its own unit-test suite.

## Infrastructure checks

Run against the generated Compose file and Dockerfiles:

- Compose file exists and parses as YAML.
- At least one service exists; planned services are present.
- Planned networks and volumes are present.
- Required (non-defaulted) environment variables are documented in
  `.env.example`.
- Each application Dockerfile has `FROM`, `EXPOSE`, and a non-root `USER`.

## Runtime checks

Require a reachable Docker daemon:

- Daemon reachable (`docker info`).
- Containers reported and running.
- Reported health is `healthy`/`none` (never `unhealthy`/`starting`).
- Published application ports accept TCP connections.

Inter-service probes are reported as **skipped** because they require exec
access; AutoDOCK does not fake them.

## Application checks

- HTTP probe of each published application endpoint (any status `< 500`
  counts as reachable).
- Internal data stores are reported **not_applicable**: their connectivity is
  covered by container health checks, and their ports are intentionally not
  published.

## Status semantics

| Status | Meaning |
| --- | --- |
| `passed` | Check ran and succeeded |
| `failed` | Check ran and failed |
| `skipped` | Check could not run (e.g. no daemon) |
| `not_applicable` | Check does not apply |

Skipped and not-applicable are **never** counted as passed.

## Unit tests

```bash
python -m pytest -v
```

All Docker interactions are mocked via an injectable runner/client. Tests cover
invalid repositories, missing Docker, malformed Compose, failed builds,
unhealthy services, missing env vars, permission errors, existing
infrastructure, approval rejection, monitoring recovery/cooldowns, and report
redaction.

## Integration tests

```bash
AUTODOCK_DOCKER_INTEGRATION=1 python -m pytest -m integration -v
```

These require a real daemon and are skipped otherwise.
