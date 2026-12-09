# Security Reference

AutoDOCK performs **static configuration analysis**. A clean result means the
checked configuration has no known issues from the rules below; it is not a
vulnerability assessment of application code or third-party dependencies.

## Checks

| Rule | Finding | Default severity |
| --- | --- | --- |
| AD-SEC-001 | Data-store port published to host | High |
| AD-SEC-002 | Port bound to all host interfaces | Medium |
| AD-SEC-003 | Privileged container | Critical |
| AD-SEC-004 | Extra Linux capabilities | Medium |
| AD-SEC-005 | Container user is root | High |
| AD-SEC-006 | Missing health check | Low |
| AD-SEC-007 | Missing resource limits | Low |
| AD-SEC-008 | Hardcoded secret in environment | Critical |
| AD-SEC-009 | Debug mode enabled | Medium |
| AD-SEC-010 | Docker socket mounted | Critical |
| AD-SEC-011 | Sensitive host path bind-mounted | High |
| AD-SEC-012 | Dockerfile runs as root | High |
| AD-SEC-013 | Unpinned base image | Medium |
| AD-SEC-014 | Possible secret in Dockerfile | Critical |
| AD-SEC-015 | No Dockerfile HEALTHCHECK | Informational |
| AD-SEC-016 | Non-placeholder secret in `.env.example` | Medium |
| AD-SEC-017 | Planned data store has published port | High |

## Secret handling

- `.env` and key files are detected by name and never read or copied into
  reports.
- Generated environments use `${VAR:-placeholder}` syntax.
- Reports redact keys matching password/secret/token/key/credential, literal
  `key=value` secrets, and credentials embedded in URLs.
- Never commit a real `.env`. Replace placeholders before deploying.

## Recommended baseline

- Run as non-root; keep `no-new-privileges` enabled.
- Publish only application ports, bound to `127.0.0.1` when possible.
- Pin base images by tag or digest.
- Define health checks and resource limits for every service.
- Keep data-store ports on the internal network.
- Do not mount `docker.sock`; do not bind-mount `/`, `/etc` or `/home`.
- Use a secret manager or runtime environment injection for credentials.

## Out of scope

- Dependency CVE scanning.
- Application-level authn/authz review.
- Runtime intrusion detection.
- Image signing/provenance.
