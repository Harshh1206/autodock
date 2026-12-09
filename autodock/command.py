"""Deterministic parsing of ``/autodock`` invocation arguments.

The slash-command prompt in ``.opencode/commands/autodock.md`` (and the Claude
Code equivalent) hands the agent a raw argument string. This module encodes the
routing rules in one place so the same behaviour can be documented, verified by
the installer and covered by tests, instead of existing only as prose.

Rules
-----
* Empty input -> full workflow (``run``) on the current directory.
* A first token matching a known operation -> that operation; the next
  non-flag token is the target repository (default ``.``).
* Anything else -> the whole input is treated as a repository path and the full
  workflow (``run``) is executed.

The result is advisory for the agent: it never executes anything itself and
never bypasses approvals.
"""

from __future__ import annotations

import shlex
from dataclasses import dataclass, field
from typing import List, Tuple

# Operations understood by the CLI. ``run`` is the full workflow.
OPERATIONS: Tuple[str, ...] = (
    "scan",
    "plan",
    "generate",
    "validate",
    "deploy",
    "test",
    "monitor",
    "status",
    "report",
    "stop",
    "run",
)

DEFAULT_OPERATION = "run"
DEFAULT_TARGET = "."

# Operations that mutate or tear down a running system and therefore require
# explicit approval by the human operator.
RISKY_OPERATIONS = frozenset({"deploy", "stop"})


@dataclass
class Invocation:
    """A parsed ``/autodock`` invocation."""

    operation: str
    target: str
    flags: List[str] = field(default_factory=list)
    raw: str = ""

    @property
    def is_full_workflow(self) -> bool:
        return self.operation == "run"

    @property
    def requires_approval(self) -> bool:
        return self.operation in RISKY_OPERATIONS

    def to_dict(self) -> dict:
        return {
            "operation": self.operation,
            "target": self.target,
            "flags": list(self.flags),
            "raw": self.raw,
        }


def parse_invocation(arguments: str | None) -> Invocation:
    """Parse the raw ``$ARGUMENTS`` string into an :class:`Invocation`.

    Raises ``ValueError`` for malformed shell quoting so callers can report a
    clear error rather than guessing.
    """
    raw = "" if arguments is None else str(arguments).strip()
    try:
        tokens = shlex.split(raw)
    except ValueError as exc:  # unbalanced quotes
        raise ValueError(f"Could not parse arguments: {exc}") from exc

    if not tokens:
        return Invocation(DEFAULT_OPERATION, DEFAULT_TARGET, [], raw)

    first = tokens[0]
    flags = [t for t in tokens[1:] if t.startswith("-")]
    positionals = [t for t in tokens[1:] if not t.startswith("-")]

    if first in OPERATIONS:
        target = positionals[0] if positionals else DEFAULT_TARGET
        return Invocation(first, target, flags, raw)

    # No operation keyword: treat the input as a repository path + full workflow.
    target = first
    return Invocation(DEFAULT_OPERATION, target, flags, raw)


def cli_argv(invocation: Invocation, *, non_interactive: bool = False) -> List[str]:
    """Translate a parsed invocation into ``autodock`` CLI arguments.

    This helper is used by tests and documentation tooling; the agent is free to
    add flags such as ``--approve-risky`` only after explicit human approval.
    """
    argv = [invocation.operation, invocation.target]
    argv.extend(invocation.flags)
    if non_interactive and "--non-interactive" not in argv:
        argv.append("--non-interactive")
    return argv
