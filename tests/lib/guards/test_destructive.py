"""Port of tests/destructive-command-guard.test.ts (recognizer part)."""
import pytest
from odd_claude.lib.guards.destructive import recognize_destructive_commands as recognize

from .cases import CASES


def ids(v):
    return v[:50] if isinstance(v, str) else None


@pytest.mark.parametrize("command", [*CASES["destructive"], *CASES["compoundRemovals"]], ids=ids)
def test_recognizes_executable_destruction(command):
    matches = recognize(command)
    assert matches
    assert all(0 <= m.trigger_index < len(command) for m in matches)


@pytest.mark.parametrize("command", [*CASES["ordinary"], *CASES["ordinaryCompound"]], ids=ids)
def test_leaves_ordinary_commands_and_prose_unchanged(command):
    assert recognize(command) == []


def test_recognizes_later_compound_destruction_and_shell_wrappers_without_matching_quoted_prose():
    matches = recognize("echo 'rm -rf /'; env X=1 sh -c 'rm --recursive ./data'")
    assert len(matches) == 1
    assert matches[0].kind == "filesystem"
    assert matches[0].hard_deny is False


@pytest.mark.parametrize("command", CASES["hardDeny"], ids=ids)
def test_root_home_recursive_removal_and_destructive_git_retain_hard_denial(command):
    assert recognize(command)[0].hard_deny is True


@pytest.mark.parametrize("command", ["if true; then rm -rf data; fi", 'for d in a b; do rm -rf "$d"; done', "echo `rm -rf data`", "eval 'rm -rf data'"])
def test_issue_2285_examples_are_recursive_filesystem_data_loss_like_a_plain_rm(command):
    matches = recognize(command)
    assert any(m.kind == "filesystem" for m in matches)
    assert all(not m.hard_deny for m in matches)


@pytest.mark.parametrize("command", CASES["reservedHard"], ids=ids)
def test_root_home_removal_behind_reserved_words_backticks_or_eval_keeps_its_hard_denial(command):
    assert any(m.hard_deny for m in recognize(command))
