# OpenCode Integration

AutoDOCK ships a portable Agent Skill (`SKILL.md`) and a native OpenCode slash
command (`/autodock`).

## What OpenCode 1.19+ discovers

| Kind | Project | Global |
| --- | --- | --- |
| Skill | `.opencode/skills/autodock/SKILL.md` | `~/.config/opencode/skills/autodock/SKILL.md` |
| Command | `.opencode/commands/autodock.md` | `~/.config/opencode/commands/autodock.md` |

OpenCode also reads compatibility locations: skills under `.claude/skills` and
`.agents/skills`. The command directory must be `commands/` (the legacy singular
`command/` is still discovered, but new installs use `commands/`).

## Install

Automatic (recommended):

```bash
python scripts/install_agents.py --agents opencode --scope project
python scripts/install_agents.py --agents opencode --scope user
```

This copies `SKILL.md` and the `/autodock` command into the chosen scope and
refuses to overwrite an existing user skill without `--force`.

Manual (project scope):

```bash
mkdir -p .opencode/skills/autodock .opencode/commands
cp SKILL.md .opencode/skills/autodock/SKILL.md
cp integrations/opencode/commands/autodock.md .opencode/commands/autodock.md
```

## Use

In the OpenCode TUI, type one of:

```text
/autodock
/autodock scan ./backend
/autodock plan ./project
/autodock generate ./project
/autodock validate ./project
/autodock deploy ./project
/autodock test ./project
/autodock status ./project
/autodock monitor ./project
/autodock report ./project
/autodock stop ./project
```

`/autodock` with no arguments runs the complete workflow. The command expands
`$ARGUMENTS` into the prompt; the agent then loads the `autodock` skill and runs
the engine. OpenCode reloads command files automatically, but a newly added
skill may need a restart.

## Verify

```bash
python scripts/install_agents.py --agents opencode --scope project --verify
```

Confirms the skill and command exist and that the command contains `$ARGUMENTS`.

## Notes

- The skill instructs the agent to run the Python CLI; the CLI — not the model —
  performs Docker operations and enforces approvals.
- `deploy` and `stop` (and overwriting infrastructure) still require the user's
  explicit approval through the engine.
