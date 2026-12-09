"""Approval gate for risky operations.

AutoDOCK may scan, plan, generate *proposed* files and run read-only
validations on its own. Anything that overwrites infrastructure, deletes
resources, publishes ports, or otherwise mutates a running system must be
explicitly approved. Each risky action is approved independently -- a previous
approval never implies blanket permission.
"""

from __future__ import annotations

import sys
from typing import Callable, List, Optional

from .models import ApprovalRecord

RISKY_ACTIONS = {
    "overwrite_infrastructure",
    "remove_containers",
    "remove_images",
    "remove_volumes",
    "delete_persistent_data",
    "change_application_config",
    "expose_network_port",
    "replace_service",
    "destructive_cleanup",
    "deploy",
}

# Substring markers used to conservatively classify an action as risky.
_RISKY_MARKERS = (
    "overwrite",
    "remove",
    "delete",
    "destroy",
    "clean",
    "prune",
    "expose",
    "replace",
    "deploy",
    "change",
)


class ApprovalDenied(PermissionError):
    """Raised when a risky operation is not approved."""


def is_risky(action: str) -> bool:
    if action in RISKY_ACTIONS:
        return True
    lowered = action.lower()
    return any(marker in lowered for marker in _RISKY_MARKERS)


class ApprovalManager:
    def __init__(
        self,
        auto_approve_risky: bool = False,
        interactive: Optional[bool] = None,
        input_fn: Callable[[str], str] = input,
        output_fn: Callable[[str], None] = print,
    ) -> None:
        self.auto_approve_risky = auto_approve_risky
        self.interactive = sys.stdin.isatty() if interactive is None else interactive
        self._input = input_fn
        self._output = output_fn
        self.records: List[ApprovalRecord] = []

    def request(
        self,
        action: str,
        description: str,
        consequences: str,
        approved: Optional[bool] = None,
    ) -> bool:
        """Request approval for an action and record the decision.

        ``approved`` allows a caller to inject a pre-made decision (used by
        non-interactive orchestration/tests). It is still recorded per action.
        """
        risky = is_risky(action)
        if approved is not None:
            decision = bool(approved)
            by, reason = "caller", "explicit decision"
        elif not risky:
            decision = True
            by, reason = "auto", "non-risky action"
        elif self.auto_approve_risky:
            decision = True
            by, reason = "flag", "auto-approved via --approve-risky"
        elif not self.interactive:
            decision = False
            by, reason = "auto", "non-interactive without --approve-risky"
        else:
            decision = self._prompt(action, description, consequences)
            by, reason = "user", "interactive response"

        self.records.append(
            ApprovalRecord(
                action=action,
                description=description,
                consequences=consequences,
                approved=decision,
                decided_by=by,
                reason=reason,
            )
        )
        return decision

    def require(
        self,
        action: str,
        description: str,
        consequences: str,
        approved: Optional[bool] = None,
    ) -> None:
        if not self.request(action, description, consequences, approved=approved):
            raise ApprovalDenied(
                f"Action '{action}' was not approved. {description}"
            )

    def _prompt(self, action: str, description: str, consequences: str) -> bool:
        self._output("")
        self._output("=" * 68)
        self._output(f"AUTODOCK APPROVAL REQUIRED: {action}")
        self._output("-" * 68)
        self._output(f"Action:       {description}")
        self._output(f"Consequences: {consequences}")
        self._output("=" * 68)
        try:
            answer = self._input("Approve this action? [y/N]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            self._output("No response received; treating as DENIED.")
            return False
        return answer in {"y", "yes"}

    def summary(self) -> List[dict]:
        return [record.to_dict() for record in self.records]
