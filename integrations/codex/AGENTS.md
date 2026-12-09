# AutoDOCK for Codex

Codex has no native slash-command interface. It discovers Agent Skills under
`.agents/skills/` (project) and `~/.agents/skills/` (user), and reads `AGENTS.md`
for repository guidance. AutoDOCK provides both, so Codex can discover and invoke
it through the skill workflow.

## Install the skill

```bash
# project scope (recommended)
python scripts/install_agents.py --agents codex --scope project
# or user scope
python scripts/install_agents.py --agents codex --scope user
```

Manual:

```bash
mkdir -p .agents/skills/autodock        # or ~/.agents/skills/autodock
cp SKILL.md .agents/skills/autodock/SKILL.md
```

## Project instructions

Add the following to your project's `AGENTS.md`:

```markdown
## Container infrastructure

Use the `autodock` skill for containerization and Docker work. Locate the
AutoDOCK checkout (`$AUTODOCK_HOME`, or the directory containing
`autodock/cli.py`), then invoke the CLI with the project's virtualenv:

- `<autodock>/.venv/bin/python <autodock>/scripts/autodock.py scan <repo>`
- `<autodock>/.venv/bin/python <autodock>/scripts/autodock.py plan <repo>`
- `<autodock>/.venv/bin/python <autodock>/scripts/autodock.py generate <repo>`
- `<autodock>/.venv/bin/python <autodock>/scripts/autodock.py validate <repo>`
- `<autodock>/.venv/bin/python <autodock>/scripts/autodock.py run <repo>`

Operations: scan, plan, generate, validate, deploy, test, monitor, status,
report, stop. No arguments to the skill means the full workflow.

Rules:
- Never delete volumes, prune the system, or run destructive Docker commands
  without explicit user approval for that exact action.
- Never call Docker directly to bypass AutoDOCK's approval gate; deploy and stop
  are risky and require consent.
- Do not claim deployment success unless AutoDOCK's verification passed.
- If the Docker daemon is unavailable, report that deploy/runtime checks were
  skipped.
- Read `autodock-out/AUTODOCK_REPORT.md` after a run.
```

## Setup the Python environment

```bash
python scripts/install.py
```

## Invoke in Codex

Because there is no slash command, ask in natural language and name the skill:

```text
Use the autodock skill to containerize ./backend.
Use the autodock skill to run the full workflow on this repository.
Use the autodock skill to check container status.
```

Codex loads the skill, locates the CLI, and orchestrates the workflow exactly as
OpenCode and Claude Code do.
