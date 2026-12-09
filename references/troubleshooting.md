# Troubleshooting Reference

## Docker daemon unavailable (exit code 3)

Symptoms: `docker info` fails, deploy/test reports runtime checks as skipped.

- Start Docker Engine/Desktop.
- Windows/WSL: enable Docker Desktop → Settings → Resources → WSL integration
  for the distro running AutoDOCK.
- Verify with `docker info`.

AutoDOCK deliberately does **not** fake a deployment when the daemon is down.

## `docker compose config` fails

- Inspect the reported line; generated YAML uses quoted port strings and
  `${VAR:-default}` placeholders.
- Ensure Compose v2 is installed (`docker compose version`).
- Run `autodock generate` again after editing, then re-validate.

## Containers are unhealthy

1. `docker compose -f autodock-out/docker-compose.yml ps`
2. `docker compose -f autodock-out/docker-compose.yml logs <service>`
3. Check the application listens on the expected port and binds `0.0.0.0`.
4. Verify start commands (`.env`/Compose `command`) match the framework.

Never delete volumes to "fix" health.

## Port already in use

- Change the host port mapping in the generated Compose file.
- Publishing a new/changed port is a risky action and requires approval.

## Missing environment variables

Copy `autodock-out/.env.example` to `.env` next to the Compose file and replace
placeholders. Compose interpolation reads `.env` from the Compose file's
directory. Never commit the real `.env`.

## Permission errors

- Output directory is not writable: choose `--out` elsewhere.
- Build context unreadable: fix ownership/permissions.
- `permission denied` on Docker socket: add the user to the `docker` group or
  use an accessible context.

## Existing infrastructure conflicts

`generate` lists conflicting files and refuses to overwrite without approval.
Review the diff first. Use `--approve-risky` only after confirming the impact,
or move existing files aside manually.

## Approval denied (exit code 2)

Expected in non-interactive mode for risky actions. Re-run interactively, or
pass `--approve-risky` after reviewing the proposed action and consequences.

## Monitor keeps restarting a service

- Cooldowns and `--max-restarts` bound restart attempts to prevent loops.
- Check logs and the root cause; the monitor will stop restarting once the
  limit is reached.
- The monitor never deletes volumes or rebuilds images.

## Templates not found

Templates are resolved relative to the source checkout. Run from the repository
or use an editable install (`python scripts/install.py`) rather than a relocated
wheel.
