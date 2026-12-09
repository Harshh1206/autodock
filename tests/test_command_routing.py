from __future__ import annotations

import pytest

import autodock.cli as cli
from autodock.command import (
    OPERATIONS,
    Invocation,
    cli_argv,
    parse_invocation,
)


def test_empty_arguments_run_full_workflow():
    inv = parse_invocation("")
    assert inv.operation == "run"
    assert inv.target == "."
    assert inv.is_full_workflow is True


def test_none_arguments_run_full_workflow():
    inv = parse_invocation(None)
    assert inv.operation == "run"
    assert inv.target == "."


@pytest.mark.parametrize("op", OPERATIONS)
def test_each_operation_with_default_target(op):
    inv = parse_invocation(op)
    assert inv.operation == op
    assert inv.target == "."


def test_scan_with_path():
    inv = parse_invocation("scan ./backend")
    assert inv.operation == "scan"
    assert inv.target == "./backend"


def test_plan_with_path():
    inv = parse_invocation("plan ./project")
    assert inv.operation == "plan"
    assert inv.target == "./project"


def test_bare_path_runs_full_workflow():
    inv = parse_invocation("./backend")
    assert inv.operation == "run"
    assert inv.target == "./backend"


def test_unknown_word_is_treated_as_path():
    inv = parse_invocation("someproj")
    assert inv.operation == "run"
    assert inv.target == "someproj"


def test_quoted_path_with_spaces():
    inv = parse_invocation('scan "./my project"')
    assert inv.operation == "scan"
    assert inv.target == "./my project"


def test_flags_are_captured():
    inv = parse_invocation("scan ./backend --json")
    assert inv.operation == "scan"
    assert inv.target == "./backend"
    assert inv.flags == ["--json"]


def test_invalid_quoting_raises():
    with pytest.raises(ValueError):
        parse_invocation('scan "unbalanced')


def test_requires_approval_flag():
    assert parse_invocation("deploy .").requires_approval is True
    assert parse_invocation("stop .").requires_approval is True
    assert parse_invocation("scan .").requires_approval is False


def test_cli_argv_translation():
    inv = Invocation("scan", "./backend", ["--json"], "scan ./backend --json")
    assert cli_argv(inv) == ["scan", "./backend", "--json"]
    assert cli_argv(inv, non_interactive=True) == ["scan", "./backend", "--json", "--non-interactive"]


@pytest.mark.parametrize("op", OPERATIONS)
def test_parsed_operation_is_accepted_by_cli_parser(op):
    inv = parse_invocation(f"{op} /tmp/target")
    args = cli.build_parser().parse_args(cli_argv(inv))
    assert args.command == op
    assert args.project == "/tmp/target"
