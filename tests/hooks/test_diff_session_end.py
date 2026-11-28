"""Differential: SessionEnd (scratch removal, ended status, title reset, resume hint) against v9."""
import json

import pytest

from hooks.hookkit import Duo, needs_v9

pytestmark = needs_v9

CASES = [
    {"session_id": "abc-1_X", "reason": "logout"},
    {"session_id": "s1", "reason": "clear"},
    {"session_id": "s9", "cwd": "/w/p"},
    {},
    {"reason": "other"},
    {"session_id": 7},
    {"session_id": "../keep"},
    {"session_id": "a b"},
    {"session_id": "x" * 129},
    {"session_id": "x" * 128},
    {"session_id": "ok\n"},
    {"session_id": "dot.id"},
    {"session_id": "s-é"},
]


@pytest.mark.parametrize("n", range(len(CASES)))
def test_session_end_matches_v9(tmp_path, n):
    d = Duo(tmp_path)

    def scratch(sb):
        for name in ("s1", "keep", "abc-1_X"):
            (sb.data / "scratch" / name / "sub").mkdir(parents=True)
            (sb.data / "scratch" / name / "sub" / "f.txt").write_text("x")

    d.each(scratch)
    d.run("SessionEnd", json.dumps(CASES[n], ensure_ascii=False))
    d.same_tree(f"case {n}")
