# Claude Code Integration

AutoDOCK uses the standard Agent Skills `SKILL.md` format and an optional native
slash command.

## Install

Automatic (recommended):

```bash
python scripts/install_agents.py --agents claude --scope project
python scripts/install_agents.py --agents claude --scope user
```

Manual (project scope):

```bash
mkdir -p .claude/skills/autodock .claude/commands
cp SKILL.md .claude/skills/autodock/SKILL.md
cp integrations/claude-code/commands/autodock.md .claude/commands/autodock.md
```

User scope uses `~/.claude/skills/autodock/` and `~/.claude/commands/`.

## Use

Claude Code auto-discovers `.claude/skills/*/SKILL.md`. The optional command is
invoked as:

```text
/autodock
/autodock scan ./backend
/autodock deploy ./project
```

`/autodock` with no arguments runs the complete workflow. The command body uses
`$ARGUMENTS`; the agent loads the `autodock` skill and runs the engine.

## Verify

```bash
python scripts/install_agents.py --agents claude --scope project --verify
```

## Notes

- The skill instructs the agent to run the CLI; the CLI, not the model, performs
  Docker operations and enforces approvals.
- Risky operations remain gated by the CLI's approval manager and require the
  user's explicit consent per action.
