---
name: autodock
description: Use when an AI coding agent must containerize an existing repository or maintain Docker infrastructure — scan a repo, design a container architecture, generate Dockerfiles and docker-compose files, build/deploy/stop containers, run validation and security analysis, operate persistent monitoring, and produce AUTODOCK_REPORT.md. Trigger on phrases like "containerize this project", "write a Dockerfile", "add docker-compose", "deploy this app", "check my containers", or "monitor my containers", and on the /autodock slash command.
license: MIT
compatibility: Agent Skills standard. Works with OpenCode, Claude Code, Codex and compatible hosts.
metadata:
  version: "1.0.0"
  language: python
  runtime: docker
---

# AutoDOCK v1.0 — Container Infrastructure Engineer

AutoDOCK turns an existing repository into a reviewed, reproducible Docker
Compose deployment, then validates, builds, deploys, tests, analyzes and
monitors it, and writes `AUTODOCK_REPORT.md` plus its JSON equivalent.

**You are the orchestrator. The Python engine performs every deterministic and
risky operation.** You inspect, explain, ask for approval and report. You never
invent CLI commands, never call Docker directly for risky work, and never bypass
the engine's approval gate.

---

## 1. When to activate

Activate when the user wants to:

- Containerize a repository, or create/repair Dockerfiles and Compose files.
- Build, deploy, stop, inspect or monitor a containerized application.
- Validate or security-review a generated Docker setup.
- Produce an infrastructure / security / health report.
- Run `/autodock` (with or without a subcommand).

Do **not** activate for pure application-code changes that do not involve
containers, and do not fabricate Docker work when the user has not asked for it.

---

## 2. Discover the project root and the CLI (do this first)

1. **Project root** — the repository to containerize is, in order of precedence:
   the path passed to `/autodock`, then the current working directory. Confirm it
   contains source or manifests (`pyproject.toml`, `package.json`, `pom.xml`,
   `requirements.txt`, `go.mod`, etc.). If the path does not exist, stop and ask;
   never scan a parent directory by guesswork.
2. **AutoDOCK checkout / engine location** — locate the engine, in order:
   1. `$AUTODOCK_HOME` if set.
   2. The directory containing `autodock/cli.py` and `scripts/autodock.py`
      (search upward from the project root and from your working directory).
   3. The AutoDOCK installation known to the host (e.g. the skill's base dir).
3. **Python environment** — choose the first that works:
   1. `$AUTODOCK_PYTHON` if set.
   2. `<autodock>/.venv/bin/python` (Windows: `.venv\Scripts\python.exe`).
   3. An installed `autodock` / `autodock.exe` on `PATH`.
   4. `python3` / `python` running `scripts/autodock.py`.

Invoke the CLI as one of:

```bash
<venv-python> <autodock>/scripts/autodock.py <command> <repo> [flags]
<autodock>/.venv/bin/autodock <command> <repo> [flags]
autodock <command> <repo> [flags]
```

Always pass the target as an explicit path. Prefer `--out <project>/autodock-out`
(default) so artifacts are colocated with the project. Verify the CLI is
reachable with `<...> --version` before starting; if it is missing, tell the user
to run `python scripts/install.py` instead of substituting raw Docker commands.

---

## 3. Orchestrator vs engine

| You (agent) do autonomously | Engine does deterministically |
| --- | --- |
| Inspect files, read manifests | Scan, parse manifests, write inventory |
| Explain findings and trade-offs | Produce the architecture plan |
| Draft the proposed architecture | Render Dockerfiles, Compose, `.env.example`, health script |
| Run read-only validation | Parse Compose, check services/networks/volumes |
| Summarize security findings | Static security analysis |
| Present results and ask for approval | Gate deploy/stop/overwrite behind approvals |
| Generate the report | Build, deploy, health-check, monitor |

You may **read** any artifact and **run** read-only commands
(`scan`, `plan`, `validate`, `test`, `status`, `report`, `monitor --once`).
Anything that mutates the host or a running stack goes through the engine and
its approval gate.

---

## 4. Subcommand routing

Parse the invocation with the rules in `autodock/command.py`:

| Invocation | Operation | Engine command |
| --- | --- | --- |
| `/autodock` | full workflow (16 steps) | `run <repo>` |
| `/autodock scan [path]` | repository scan | `scan <path> --json` |
| `/autodock plan [path]` | architecture planning | `plan <path>` |
| `/autodock generate [path]` | infrastructure generation | `generate <path>` |
| `/autodock validate [path]` | read-only config validation | `validate <path>` |
| `/autodock deploy [path]` | build + deploy + verify | `deploy <path>` |
| `/autodock test [path]` | infra/runtime/app checks | `test <path>` |
| `/autodock monitor [path]` | monitoring loop | `monitor <path> --once` (or `--iterations N`) |
| `/autodock status [path]` | runtime status (read-only) | `status <path>` |
| `/autodock report [path]` | report generation | `report <path>` |
| `/autodock stop [path]` | safe shutdown (volumes kept) | `stop <path>` (needs approval) |

Routing rules:

- No arguments → run the complete workflow on the current directory.
- First token is a known operation → run that operation on the next token
  (default `.`).
- Otherwise the whole input is a repository path → run the complete workflow on
  it.
- If an operation is unavailable or the CLI rejects it, report the actual error.
  Never pretend a stage succeeded.

---

## 5. Approval and safety model

You may do these **without** asking:

- Inspect files, scan repositories, analyze architecture, draft proposed plans.
- Run read-only validation, security analysis, status and reports.

You **must request explicit approval** (the engine will prompt, or you pass
`--approve-risky` only after the human explicitly says yes) before:

- Overwriting existing infrastructure (Dockerfiles, Compose, env examples).
- Deploying, replacing or stopping/removing containers or services.
- Exposing new host ports.
- Removing images or volumes, or deleting persistent data.
- Changing application configuration or running destructive cleanup.

Rules that must never be broken:

1. Never run `docker compose down --volumes`, `docker system prune`,
   `docker volume rm` or similar without approval for that exact action.
2. Never delete persistent data to "fix" a failing container.
3. Never treat one approval as permission for a different action.
4. Never report success unless post-deploy verification actually passed.
5. Never put secrets in Dockerfiles, Compose, reports or logs.
6. Never call Docker directly to bypass the engine's approval gate.

`stop` uses `docker compose down` **without `--volumes`**: containers and the
project network are removed, named volumes are preserved.

Exit codes: `0` success · `1` failure · `2` approval denied · `3` Docker
unavailable.

---

## 6. Full workflow (`/autodock` with no arguments)

Execute in order; do not silently skip a failed stage.

1. **Discover repository** — confirm the path and that it looks like a project.
2. **Scan** — `scan <repo> --json`. Read detected languages, frameworks,
   manifests, entry points, data stores, existing infrastructure and
   `uncertainties`.
3. **Analyze** — explain what the inventory implies; call out uncertainty rather
   than guessing. Trust dependency evidence over directory names.
4. **Design architecture** — `plan <repo>`. Review services, ports, volumes,
   env vars, startup order, health checks, risks.
5. **Present for review** — summarize the proposed services and risks. Do not
   invent databases/caches the code does not use.
6. **Generate** — `generate <repo>`. If existing files would be overwritten the
   engine raises an approval request; relay conflicts and ask.
7. **Validate** — `validate <repo>`. Confirm the Compose file parses and
   required services/networks/volumes/environment documentation are present.
8. **Build** — part of `deploy`; images build from generated Dockerfiles.
9. **Deployment approval** — deploy publishes ports and recreates containers, so
   it is risky. Ask before deploying unless the human already approved this exact
   deploy.
10. **Deploy** — `deploy <repo>`. The engine builds, starts and waits for health.
11. **Health validation** — confirm containers are healthy and endpoints answer;
    inspect logs on failure.
12. **Test** — `test <repo>`. Distinguish `passed`, `failed`, `skipped` and
    `not_applicable`. **Skipped is not passed.**
13. **Security analysis** — run during `run`/`report`. Report findings by
    severity. This is static configuration analysis, not a vulnerability scan.
14. **Monitoring** — `monitor <repo> --once` to verify probes, or start a bounded
    loop (`--iterations N`). Do not leave an unbounded loop blocking the session;
    it is designed to run independently after the agent exits.
15. **Report** — `report <repo>` (also produced by `run`). Emit
    `AUTODOCK_REPORT.md` and `AUTODOCK_REPORT.json`.
16. **Summarize** — present the concise completion summary (section 8).

If Docker is unavailable, do the static stages (scan/plan/generate/validate/
test/report) and state clearly that build, deploy, status and runtime checks were
skipped. Do not claim a working deployment.

---

## 7. Interpreting artifacts

Everything is written under `<project>/autodock-out/`:

- `autodock-inventory.json` — what was detected and what is uncertain.
- `architecture-plan.json` — services, ports, volumes, env, dependencies, risks.
- `generated-files.json` — what `generate` wrote.
- `docker-compose.yml`, `.env.example`, `autodock-healthcheck.sh`.
- `validation.json` — read-only infrastructure validation results.
- `deployment-result.json` — deploy steps and verification (only if deployed).
- `test-results.json` — layered checks with per-status counts.
- `security-findings.json` — static configuration findings.
- `AUTODOCK_REPORT.md` / `AUTODOCK_REPORT.json` — final report.

Read these files to answer questions with evidence. Never claim a service is
healthy, deployed, or secure without a corresponding artifact or command result.

---

## 8. Completion summary format

Only display **SUCCESS** when the engine actually verified the operation.

```
AUTODOCK v1.0
Container Infrastructure Engineer

[1/8] Repository scan ............ COMPLETE
[2/8] Architecture planning ...... COMPLETE
[3/8] Infrastructure generation .. COMPLETE
[4/8] Configuration validation ... COMPLETE
[5/8] Docker build ............... COMPLETE
[6/8] Deployment ................. COMPLETE
[7/8] Health validation .......... COMPLETE
[8/8] Reporting .................. COMPLETE

Deployment status: SUCCESS   (or SKIPPED / FAILED / DENIED — never fake SUCCESS)

Containers: 4
Healthy: 4
Unhealthy: 0

Security findings: 2
Recommendations: 3

Report: autodock-out/AUTODOCK_REPORT.md
```

For a single subcommand, report only that stage's real result.

---

## 9. Diagnosing failures

- **Docker daemon unavailable (exit 3)** — report that build/deploy/status were
  skipped; suggest starting Docker / enabling WSL integration. Do not fake a
  deployment.
- **Approval denied (exit 2)** — the human declined; stop the risky step, keep
  the artifacts, and explain what was not done.
- **Validation/build failure (exit 1)** — read the reported file/line and logs,
  fix the cause, and re-run the relevant stage. Never wipe volumes to "fix" it.
- **Unhealthy container** — inspect `docker compose -f autodock-out/docker-compose.yml
  ps` and `logs <service>`; check the app binds `0.0.0.0` on the expected port.
- **Uncertain stack** — record the uncertainty, produce a conservative plan, and
  ask the user instead of guessing destructive defaults.

When a stage fails, explain what happened and what you will try next; do not move
on as if it passed.

---

## 10. Host notes (portable skill)

- **OpenCode** — project skill at `.opencode/skills/autodock/SKILL.md`, command at
  `.opencode/commands/autodock.md`; global equivalents under
  `~/.config/opencode/`. `/autodock` is available after install.
- **Claude Code** — `.claude/skills/autodock/SKILL.md` (or `~/.claude/skills/`),
  optional command at `.claude/commands/autodock.md`; invoke `/autodock`.
- **Codex / Agent Skills hosts** — `.agents/skills/autodock/SKILL.md` (or
  `~/.agents/skills/`) plus the snippet in `AGENTS.md`. Codex has no native slash
  command; ask it to "use the autodock skill to containerize `<repo>`".

Install into any supported host with:

```bash
python scripts/install_agents.py --agents all --scope project   # or --scope user
```

---

## 11. Limitations

- Detection is heuristic (manifests, dependencies, entry-point names).
- Static security checks are configuration analysis, not a vulnerability scan.
- Generated Compose targets single-host Docker Compose, not Kubernetes.
- `monitor` restarts services only; it does not rebuild or replace them.
- Templates resolve relative to the source checkout; use the editable/source
  install that `scripts/install.py` performs.
