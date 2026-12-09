---
description: Orchestrate AutoDOCK — scan, plan, generate, validate, build/deploy, test, monitor, report, or stop container infrastructure
agent: build
---

# /autodock

Activate the **autodock** skill and orchestrate it now. Do not print these
instructions or the skill body — perform the work.

Raw arguments: `$ARGUMENTS`

## 1. Route the request

Parse the arguments using the rules in `autodock/command.py` (run
`python -c "from autodock.command import parse_invocation as p; print(p(r'''$ARGUMENTS''').to_dict())"`
from the AutoDOCK checkout if helpful):

- **Empty** → run the complete workflow on the current directory.
- **First token is an operation** (`scan`, `plan`, `generate`, `validate`,
  `deploy`, `test`, `monitor`, `status`, `report`, `stop`, `run`) → run that
  operation on the next token as the repository path (default `.`).
- **Anything else** → treat the whole input as a repository path and run the
  complete workflow on it.

If the arguments are ambiguous, choose the safest interpretation and say so.

## 2. Locate the engine and Python

Find the AutoDOCK checkout (`$AUTODOCK_HOME`, or the directory containing
`autodock/cli.py` and `scripts/autodock.py`). Use `$AUTODOCK_PYTHON`, then
`<autodock>/.venv/bin/python`, then an installed `autodock`, then `python3`/
`python` running `scripts/autodock.py`. Verify with `--version` first. Pass the
target repository as an explicit path.

## 3. Execute the operation

- Full workflow (`run`): follow SKILL.md section 6 (16 steps) — scan, analyze,
  plan, present, generate, validate, build, **ask before deploy**, deploy,
  health-check, test, security, monitor, report, summarize.
- Single operation: run exactly that CLI command and report its real result.

Never invent CLI commands. Never call Docker directly to bypass the engine.
Never report SUCCESS unless the engine verified it.

## 4. Approvals

Safe/read-only: `scan`, `plan`, `validate`, `test`, `status`, `report`,
`monitor --once`, and inspecting files — do these autonomously.

Risky: overwriting infrastructure, `deploy` (publishes ports, recreates
containers), `stop`/removal, deleting images or volumes, destructive cleanup.
Ask the user for explicit approval **for that exact action** before proceeding.
Only pass `--approve-risky` after the user says yes. `stop` preserves volumes.

## 5. Report

Use the concise summary format from SKILL.md section 8. State whether each stage
actually completed, was skipped (e.g. Docker daemon unavailable), failed, or was
denied. Point to `autodock-out/AUTODOCK_REPORT.md` when it exists.
