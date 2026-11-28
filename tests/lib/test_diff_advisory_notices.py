"""Differential test: Python lib/advisory_notices.py against compiled v9 on the same inputs and state."""
import pytest

from odd_claude.lib import advisory_notices as an
from odd_claude.lib.context import write_delegation_mode
from odd_claude.lib.state import StateOptions

from .v9_oracle import needs_v9, v9_many

pytestmark = needs_v9

CMDS = [
    "git commit -m x", "git push origin main", "git -C /r commit -am y", "gh pr create --fill", "gh pr merge 3", "git add . && git commit -m z",
    "git status", "npm test", "gh pr view 3", "git\tcommit", "git commit", "git\u0085commit", "git\x1ccommit", "git commit", "git commit\n", "git commitx",
    "git;commit", "git a;b commit", "git a\nb commit", "gh x pr create", "gh pr merge", "gh pr  merge", "gh pr merge x", "xgit commit", "git_ commit",
    "égit commit", "git﻿commit", "echo git commit", "GIT commit", "git push", "gh pr create", "", 5, None, ["git commit"],
]
INPUTS = [
    None, 5, "x", [], {}, {"tool_name": 5}, {"tool_name": "Edit"}, {"tool_name": "Write", "agent_id": "a"}, {"tool_name": "NotebookEdit", "agent_type": "w"},
    {"tool_name": "Edit", "agent_id": ""}, {"tool_name": "Edit", "agent_id": 0}, {"tool_name": "Edit", "agent_id": 1}, {"tool_name": "Edit", "agent_id": []},
    {"tool_name": "Edit", "agent_id": {}}, {"tool_name": "Edit", "agent_id": False}, {"tool_name": "Edit", "agent_id": None}, {"tool_name": "Edit", "agent_id": -0.0},
    {"tool_name": "Read"}, {"tool_name": "bash"}, {"tool_name": "Bash"}, {"tool_name": "Bash", "agent_id": "a"},
    *[{"tool_name": "Bash", "agent_id": "a", "tool_input": t} for t in [None, 5, "x", [], {}, {"command": 5}, {"command": None}, {"command": ["git commit"]}]],
    *[{"tool_name": "Bash", "agent_id": a, "tool_input": {"command": c}} for c in CMDS for a in ["a1", True, []]],
    *[{"tool_name": "Bash", "tool_input": {"command": c}} for c in CMDS[:5]],
]


@pytest.mark.parametrize("mode", [None, "full", "organic"])
def test_advisory_notice_matches_v9(tmp_path, mode):
    if mode:
        write_delegation_mode(mode, StateOptions(data_dir=str(tmp_path)))
    o = StateOptions(data_dir=str(tmp_path))
    expected = v9_many("advisory-notices", "advisoryNotice", [[i, {"dataDir": str(tmp_path)}] for i in INPUTS])
    assert [an.advisory_notice(i, o) for i in INPUTS] == expected


def test_advisory_notice_with_a_corrupt_mode_file_matches_v9(tmp_path):
    (tmp_path / "delegation.json").write_text("{nope")
    o = StateOptions(data_dir=str(tmp_path))
    e = v9_many("advisory-notices", "advisoryNotice", [[{"tool_name": "Edit"}, {"dataDir": str(tmp_path)}]])
    assert [an.advisory_notice({"tool_name": "Edit"}, o)] == e


def test_notice_output_matches_v9():
    # None cannot cross the oracle as `undefined` (it arrives as null), so no None here; None handling is covered by the ported test.
    calls = [[], ["a"], ["a", "b"], ["", ""], ["x", "y", "z"], ["é", "\U0001f600"]]
    assert [an.notice_output(*c) for c in calls] == v9_many("advisory-notices", "noticeOutput", calls)


def test_constants_match_v9():
    # the notices are only reachable through advisoryNotice; compare through it
    r = v9_many("advisory-notices", "advisoryNotice", [[{"tool_name": "Bash", "agent_id": "a", "tool_input": {"command": "git push"}}]])
    assert r == [an.SUBAGENT_GIT_NOTICE]
