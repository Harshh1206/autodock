# Examples

## `sample-project/`

A small FastAPI service with a PostgreSQL client dependency. It is the input to
the example run.

## `generated-infrastructure/`

Artifacts produced by:

```bash
autodock scan     examples/sample-project --out examples/generated-infrastructure
autodock plan     examples/sample-project --out examples/generated-infrastructure
autodock generate examples/sample-project --out examples/generated-infrastructure --approve-risky
autodock report   examples/sample-project --out examples/generated-infrastructure
```

Contents:

- `docker-compose.yml` — app + internal PostgreSQL, health checks, volume,
  resource limits. The build context was rewritten to `../sample-project` so the
  example is portable; live runs use an absolute build context.
- `.env.example` — placeholder credentials only.
- `architecture-plan.json` — the machine-readable plan.
- `autodock-inventory.json` — the scan result.
- `security-findings.json` — static findings for this compose.
- `AUTODOCK_REPORT.md` / `AUTODOCK_REPORT.json` — sample reports. They show a
  run where deployment was **not** executed (no reachable Docker daemon in the
  assembly environment), so runtime/application checks are absent rather than
  falsely marked passed.

The generated app `Dockerfile.autodock.sample-project` and `.dockerignore` live
next to the source in `examples/sample-project/` because Dockerfiles must be
inside the build context.

## `sample-deployment-report.md`

An illustrative *successful* deployment report showing the format when Docker
is available. It is clearly marked as illustrative and is not a claim about the
assembly environment.
