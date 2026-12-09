# Sample Deployment Report (illustrative)

> **Illustrative example.** This shows the format AutoDOCK produces on a host
> with a healthy Docker daemon. It is not a result from the environment where
> this project was assembled (that environment could not reach a Docker daemon,
> so integration tests were skipped and no real deploy was performed).

- Project: `sample-project`
- Compose: `examples/generated-infrastructure/docker-compose.yml`
- AutoDOCK version: 1.0

## Deployment steps

| Step | Result | Detail |
| --- | --- | --- |
| compose_file_exists | PASS | docker-compose.yml found |
| docker_daemon | PASS | docker daemon reachable |
| compose_validate | PASS | configuration valid |
| build | PASS | image sample-project-sample-project:latest built |
| up | PASS | app + postgres started |
| health_wait | PASS | 2 service(s) running |
| endpoint_verification | PASS | sample-project -> HTTP 200 |

## Result

- Success: **true**
- Verified: **true**

## Container health

| Service | State | Health | Restarts |
| --- | --- | --- | --- |
| sample-project | running | healthy | 0 |
| postgres | running | healthy | 0 |

## Application health

- sample-project: `/` → HTTP 200
- postgres: internal-only; health covered by `pg_isready`

## Automated checks

| Check | Layer | Status |
| --- | --- | --- |
| compose_services | infrastructure | passed |
| required_volumes_present | infrastructure | passed |
| dockerfile:sample-project | infrastructure | passed |
| containers_started | runtime | passed |
| containers_healthy | runtime | passed |
| port:sample-project:8000 | runtime | passed |
| http:sample-project | application | passed |
| connectivity:postgres | application | not_applicable |

## Security findings

- `AD-SEC-002` (medium): app port published on all interfaces — bind to
  `127.0.0.1` or front with a reverse proxy.
- `AD-SEC-015` (informational): health is defined in Compose, not the
  Dockerfile.

Static configuration checks only; not a full vulnerability assessment.

## Next actions

1. Replace placeholder credentials in `.env`.
2. Restrict the published port if the service should be local-only.
3. Run `autodock monitor examples/sample-project --interval 30`.
