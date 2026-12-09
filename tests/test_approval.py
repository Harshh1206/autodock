from __future__ import annotations

import pytest

from autodock.approval import ApprovalDenied, ApprovalManager, is_risky


def test_risky_action_classification():
    assert is_risky("deploy") is True
    assert is_risky("remove_volumes") is True
    assert is_risky("scan") is False


def test_non_interactive_denies_risky_action():
    manager = ApprovalManager(interactive=False)
    assert manager.request("deploy", "start containers", "ports will be published") is False
    with pytest.raises(ApprovalDenied):
        manager.require("remove_volumes", "delete data", "permanent data loss")
    assert len(manager.records) == 2
    assert all(record.approved is False for record in manager.records)


def test_non_risky_action_is_allowed():
    manager = ApprovalManager(interactive=False)
    assert manager.request("scan", "scan repo", "none") is True


def test_auto_approve_risky_flag():
    manager = ApprovalManager(interactive=False, auto_approve_risky=True)
    assert manager.request("deploy", "start", "ports") is True
    assert manager.records[0].decided_by == "flag"


def test_interactive_prompt_deny_then_allow():
    answers = iter(["n", "y"])
    manager = ApprovalManager(
        interactive=True,
        input_fn=lambda _prompt: next(answers),
        output_fn=lambda _line: None,
    )
    assert manager.request("deploy", "start", "ports") is False
    assert manager.request("deploy", "start", "ports") is True


def test_approval_is_per_action():
    manager = ApprovalManager(interactive=False, auto_approve_risky=True)
    assert manager.request("remove_volumes", "delete", "loss", approved=False) is False
    assert manager.request("deploy", "start", "ports") is True
    assert [r.action for r in manager.records] == ["remove_volumes", "deploy"]
