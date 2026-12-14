<p align="center">
  <img src="assets/banner.png" alt="AutoDOCK — from repository to running Docker infrastructure" width="100%" />
</p>

# AutoDOCK v1.0

**Autonomous container infrastructure engineering for AI coding agents.**

AutoDOCK inspects an existing repository, understands its stack, designs a
Docker architecture, generates reproducible infrastructure, builds and deploys
it, verifies health, analyzes risk, monitors it independently, and produces a
report. It ships as a portable Agent Skill (`SKILL.md`), a Python CLI that the
agent executes, and native slash commands for agents that support them.

- **Runtime:** Docker
- **Orchestration:** Docker Compose (single host, no Kubernetes dependency)
- **Autonomy:** approval required for risky operations
- **Language:** Python 3.10+
- **Interfaces:** `SKILL.md` + `autodock` CLI + `/autodock` slash command

---

## 1. What AutoDOCK is

AutoDOCK is a *skill plus a deterministic engine*. The AI agent is the
orchestrator: it decides what to inspect, explains the plan, asks for approval
and reports results. The Python engine does all deterministic work — scanning,
planning, rendering files, validating, building, deploying, testing, monitoring
and reporting — and enforces the approval gate for anything risky.

The agent never calls Docker directly to bypass the engine, and it never reports
success unless the engine verified it.

---

## 2. Architecture overview

```
scan → plan → generate → validate → build → deploy → test → security → report
                                            ↘
                                             monitor (independent process)
```

| Phase | Module | Output |
| --- | --- | --- |
| Scan | `autodock/scanner` | `autodock-inventory.json` |
| Plan | `autodock/architecture` | `architecture-plan.json` |
| Generate | `autodock/generator` | Dockerfiles, compose, `.env.example`, `.dockerignore` |
| Validate | `autodock/testing` + Compose CLI | `validation.json` |
| Deploy | `autodock/deployment` | `deployment-result.json` |
| Test | `autodock/testing` | `test-results.json` |
| Security | `autodock/security` | `security-findings.json` |
| Monitor | `autodock/monitoring` | `autodock-monitor-state.json`, `autodock-monitor.log` |
| Report | `autodock/reporting` | `AUTODOCK_REPORT.md`, `AUTODOCK_REPORT.json` |

Invocation routing for `/autodock` is encoded in `autodock/command.py` so the
same rules are documented, verified by the installer and covered by tests.

### Supported detection

Python, Java, JavaScript, TypeScript, Node.js, React, Next.js, FastAPI, Flask,
Django, Spring Boot, PostgreSQL, MySQL, MongoDB, Redis, RabbitMQ, Kafka, NATS.
Detection is based on manifests and dependencies, not directory names, and
records uncertainty explicitly.

---

## 3. Features

- Evidence-based repository scanning with explicit `uncertainties`.
- Reviewable architecture plans (services, ports, volumes, env, health, risks).
- Multi-stage, non-root, pinned-base Dockerfiles; internal-only data stores.
- Compose generation with health checks, restart policies, resource limits and
  named volumes; no published data-store ports; placeholder credentials only.
- Read-only configuration validation (`validate`) separate from deployment.
- Verified build/deploy with health and endpoint checks; honest failure output.
- Layered tests distinguishing `passed` / `failed` / `skipped` /
  `not_applicable` — skipped is not passed.
- Static security/configuration analysis with severity ranking.
- Independent, agent-surviving monitoring with bounded restarts (never deletes
  volumes, rebuilds or removes services).
- Redacted Markdown + JSON reports.
- Portable skill plus `/autodock` commands for OpenCode and Claude Code, and
  skill-based discovery for Codex.
- A central, safety-aware installer for all supported agents.

---

## 4. Installation

Requirements: Python 3.10+ and (for real deploys) Docker + Docker Compose v2.

```bash
# create .venv, install PyYAML, pytest and AutoDOCK in editable mode
python scripts/install.py

# also install the skill/commands into every supported agent (project scope)
python scripts/install.py --agents all --agent-scope project

# or manually
python -m venv .venv
.venv/bin/pip install -e .
```

Windows:

```powershell
python scripts\install.py
.venv\Scripts\autodock.exe --help
```

Use without installation:

```bash
python scripts/autodock.py --help
```

> On Windows/WSL, enable Docker Desktop → Settings → Resources → WSL
> integration for the distro that runs AutoDOCK, otherwise the daemon is not
> reachable.

### Central agent installer

`scripts/install_agents.py` installs the skill (and command where supported) into
OpenCode, Claude Code and Codex. Project scope is the default; user scope is
available. It **never overwrites** an existing skill/command without
confirmation (interactive prompt or `--force`); `--upgrade` backstops files
first.

```bash
python scripts/install_agents.py --agents all --scope project
python scripts/install_agents.py --agents opencode --scope user
python scripts/install_agents.py --verify
python scripts/install_agents.py --upgrade
python scripts/install_agents.py --uninstall
```

Flags: `--agents opencode,claude,codex,all`, `--scope project|user`,
`--project DIR`, `--force`, `--yes`, `--dry-run`, `--upgrade`, `--uninstall`,
`--verify`.

---

## 5. OpenCode integration

OpenCode 1.19+ discovers skills under `.opencode/skills/<id>/SKILL.md` (or
`~/.config/opencode/skills/`) and commands under `.opencode/commands/`
(or `~/.config/opencode/commands/`). It also reads compatibility skill
locations `.claude/skills` and `.agents/skills`.

```bash
python scripts/install_agents.py --agents opencode --scope project
```

Manual:

```bash
mkdir -p .opencode/skills/autodock .opencode/commands
cp SKILL.md .opencode/skills/autodock/SKILL.md
cp integrations/opencode/commands/autodock.md .opencode/commands/autodock.md
```

### How to invoke inside OpenCode

Type `/autodock` in the TUI (it expands `$ARGUMENTS`, loads the `autodock`
skill, and orchestrates the engine):

```text
/autodock
/autodock scan ./backend
/autodock plan ./project
/autodock deploy ./project
/autodock status
```

The command is recognized from the project directory. OpenCode reloads command
files automatically; a newly added skill may require a restart.

---

## 6. Claude Code integration

Claude Code auto-discovers skills under `.claude/skills/*/SKILL.md` (or
`~/.claude/skills/`) and optional commands under `.claude/commands/`.

```bash
python scripts/install_agents.py --agents claude --scope project
```

Manual:

```bash
mkdir -p .claude/skills/autodock .claude/commands
cp SKILL.md .claude/skills/autodock/SKILL.md
cp integrations/claude-code/commands/autodock.md .claude/commands/autodock.md
```

### How to invoke inside Claude Code

```text
/autodock
/autodock scan ./backend
/autodock deploy ./project
```

Without the optional command, ask Claude to "use the autodock skill to
containerize `./project`".

---

## 7. Codex integration

Codex has no native slash command. It discovers Agent Skills under
`.agents/skills/` (or `~/.agents/skills/`) and reads `AGENTS.md` for guidance.

```bash
python scripts/install_agents.py --agents codex --scope project
```

Manual:

```bash
mkdir -p .agents/skills/autodock
cp SKILL.md .agents/skills/autodock/SKILL.md
```

Add the snippet from `integrations/codex/AGENTS.md` to your project's
`AGENTS.md`.

### How to invoke inside Codex

```text
Use the autodock skill to containerize ./backend.
Use the autodock skill to run the full workflow on this repository.
Use the autodock skill to check container status.
```

---

## 8. Slash-command usage

`/autodock` is available in OpenCode and Claude Code. Routing (from
`autodock/command.py`):

| Invocation | Operation |
| --- | --- |
| `/autodock` | Complete 16-step workflow on the current directory |
| `/autodock scan [path]` | Repository scan |
| `/autodock plan [path]` | Architecture planning |
| `/autodock generate [path]` | Infrastructure generation |
| `/autodock validate [path]` | Read-only config validation |
| `/autodock deploy [path]` | Build + deploy + verify (approval) |
| `/autodock test [path]` | Infrastructure/runtime/app checks |
| `/autodock monitor [path]` | Monitoring (`--once` / `--iterations N`) |
| `/autodock status [path]` | Runtime status (read-only) |
| `/autodock report [path]` | Report generation |
| `/autodock stop [path]` | Safe shutdown, volumes preserved (approval) |
| `/autodock <path>` | Full workflow on `<path>` |

Parse rules: empty → full workflow on `.`; a known operation first → that
operation on the next token (default `.`); otherwise the whole input is treated
as a repository path and the full workflow runs.

---

## 9. Command examples

```bash
# CLI
python scripts/autodock.py scan     examples/sample-project
python scripts/autodock.py plan     examples/sample-project
python scripts/autodock.py generate examples/sample-project
python scripts/autodock.py validate examples/sample-project
python scripts/autodock.py test     examples/sample-project
python scripts/autodock.py status   examples/sample-project
python scripts/autodock.py report   examples/sample-project
python scripts/autodock.py run      examples/sample-project

# risky (require approval; --approve-risky only after user consent)
python scripts/autodock.py deploy   examples/sample-project
python scripts/autodock.py stop     examples/sample-project

cat examples/sample-project/autodock-out/AUTODOCK_REPORT.md

# agent installer
python scripts/install_agents.py --agents all --scope project
python scripts/install_agents.py --verify
```

Common CLI flags: `--out DIR` (default `<project>/autodock-out`), `--json`
(machine-readable `scan`/`plan`/`status`), `--compose FILE`,
`--approve-risky` (non-interactive approval, still recorded per action),
`--non-interactive` (never prompt; deny risky without `--approve-risky`).

Exit codes: `0` success · `1` failure · `2` approval denied · `3` Docker
unavailable.

---

## 10. Approval and safety model

AutoDOCK independently scans, plans, generates *proposed* files, validates,
tests and writes reports. It **requires explicit approval** before:

overwriting infrastructure · deploying/replacing/stopping services · removing
containers, images or volumes · deleting persistent data · changing application
config · publishing new ports · destructive cleanup.

Guarantees:

- Approvals are per action; a prior approval never authorizes a different one.
- Non-interactive runs deny risky steps unless `--approve-risky` is passed.
- `stop` runs `docker compose down` **without `--volumes`** — named volumes are
  preserved; no persistent data is deleted.
- Docker is invoked with argument arrays (no shell injection), timeouts and
  captured output.
- Deploys are never reported successful unless verification passes.
- Database ports stay internal; credentials are placeholders only.
- Generated containers run as non-root where practical, with health checks,
  restart policies and resource limits.
- Reports redact sensitive keys, literal secrets and URL credentials.

The agent is instructed never to bypass this gate by calling Docker directly.

---

## 11. Troubleshooting

- **Docker daemon unavailable (exit 3)** — start Docker Engine/Desktop; on
  Windows/WSL enable Docker Desktop WSL integration; verify with `docker info`.
  AutoDOCK reports deploy/status/runtime as skipped; it never fakes a deployment.
- **`docker compose config` fails** — inspect the reported line; generated YAML
  uses quoted port strings and `${VAR:-default}` placeholders. Ensure Compose v2.
- **Approval denied (exit 2)** — the risky step was declined; artifacts are kept
  and nothing was deployed/stopped.
- **Containers unhealthy** — `docker compose -f autodock-out/docker-compose.yml
  ps`, then `logs <service>`; check the app binds `0.0.0.0` on the expected port.
  Never delete volumes to "fix" health.
- **`/autodock` not found** — confirm the command exists at
  `.opencode/commands/autodock.md` (or `~/.config/opencode/commands/`), run
  `python scripts/install_agents.py --verify`, and restart the agent if needed.
- **CLI not found** — run `python scripts/install.py`; the skill also supports
  `python scripts/autodock.py`.

More: `references/troubleshooting.md`.

---

## 12. Uninstallation

```bash
# remove skill/commands from agents (project scope, all agents)
python scripts/install_agents.py --uninstall

# user scope
python scripts/install_agents.py --scope user --uninstall

# remove the Python environment / package
deactivate 2>/dev/null || true
rm -rf .venv
# and delete the AutoDOCK checkout if you no longer need it
```

The uninstaller only removes AutoDOCK's own skill directory and a command file
that references AutoDOCK; unrelated files are left untouched.

---

## 13. Known limitations

- Repository detection is heuristic and records uncertainty; confirm the plan.
- Security checks are static configuration analysis, **not** a vulnerability
  assessment of application code or dependencies.
- Compose generation targets single-host Docker Compose, not Kubernetes.
- The monitor restarts services only; it does not rebuild or replace them.
- Real build/deploy/status verification requires a reachable Docker daemon.
  In the environment where this version was assembled the daemon was unreachable
  from WSL, so live Docker operations were **not** executed; unit tests mock all
  Docker interactions and the two Docker integration tests are skipped unless
  `AUTODOCK_DOCKER_INTEGRATION=1`.
- Templates resolve relative to the source checkout; use an editable/source
  install (as `scripts/install.py` does) rather than a relocated wheel.
- Codex has no native slash command; use the skill via `AGENTS.md`.

---

## Testing

```bash
.venv/bin/python -m pytest -v
```

**Actual result in this environment** (Python 3.14.4, Docker daemon unreachable
from WSL, Compose v5.8.1 CLI present): **154 passed, 2 skipped**. The two skips
are the Docker integration tests, gated by `AUTODOCK_DOCKER_INTEGRATION=1`.

Coverage includes: scan/plan/generate/deploy/test/monitor/report, the new
`validate`/`status`/`stop` commands, slash-command routing, the central
installer (project/user scope, overwrite protection, upgrade, uninstall,
dry-run, verify), and skill/command asset validation.

---

## Project structure

```
AutoDock/
├── SKILL.md
├── README.md
├── .opencode/
│   ├── commands/autodock.md          # /autodock (OpenCode)
│   └── skills/autodock/SKILL.md      # discovered skill (id: autodock)
├── autodock/
│   ├── cli.py                        # scan/plan/generate/validate/deploy/
│   │                                 #   test/status/stop/monitor/report/run
│   ├── command.py                    # /autodock argument routing
│   ├── models.py
│   ├── utils.py
│   ├── approval.py
│   ├── scanner/repository_scanner.py
│   ├── architecture/planner.py
│   ├── generator/infrastructure_generator.py
│   ├── deployment/docker_manager.py
│   ├── testing/validator.py
│   ├── security/analyzer.py
│   ├── monitoring/monitor.py
│   └── reporting/report_generator.py
├── scripts/
│   ├── autodock.py
│   ├── install.py                    # Python env (+ --agents passthrough)
│   └── install_agents.py             # central agent skill/command installer
├── integrations/
│   ├── opencode/{README.md,commands/autodock.md}
│   ├── claude-code/{README.md,commands/autodock.md}
│   └── codex/AGENTS.md
├── templates/
├── references/
├── examples/
└── tests/
```

---

## License

MIT — see `LICENSE`.
