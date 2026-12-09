---
description: Orchestrate AutoDOCK — scan, plan, generate, validate, deploy, test, monitor, report, or stop container infrastructure
argument-hint: "[scan|plan|generate|validate|deploy|test|monitor|status|report|stop|run] [path]"
---

# /autodock

Activate the **autodock** skill and orchestrate it now. Do not print these
instructions — perform the work.

Raw arguments: `$ARGUMENTS`

## Route the request

Use the rules in `autodock/command.py`:

- **Empty** → run the complete workflow on the current directory.
- **First token is an operation** (`scan`, `plan`, `generate`, `validate`,
  `deploy`, `test`, `monitor`, `status`, `report`, `stop`, `run`) → run it on the
  next token as the repository path (default `.`).
- **Anything else** → treat the whole input as a repository path and run the
  full workflow on it.

## Locate the engine

Find the AutoDOCK checkout (`$AUTODOCK_HOME` or the directory with
`autodock/cli.py` and `scripts/autodock.py`). Use `$AUTODOCK_PYTHON`, then
`<autodock>/.venv/bin/python`, then an installed `autodock`, then `python3`/
`python` running `scripts/autodock.py`. Verify with `--version` first. Pass the
target repository as an explicit path.

## Execute

- Full workflow: follow SKILL.md section 6 (16 steps), asking before deploy.
- Single operation: run exactly that CLI command and report the real result.

Never invent CLI commands. Never call Docker directly to bypass the engine.
Never report SUCCESS unless the engine verified it.

## Approvals

Safe/read-only: `scan`, `plan`, `validate`, `test`, `status`, `report`,
`monitor --once`, and inspecting files — do autonomously.

Risky: overwriting infrastructure, `deploy`, `stop`/removal, deleting images or
volumes, destructive cleanup. Ask the user for explicit approval **for that exact
action** first; only then pass `--approve-risky`. `stop` preserves volumes.

Summarize using SKILL.md section 8 and point to
`autodock-out/AUTODOCK_REPORT.md` when it exists.
