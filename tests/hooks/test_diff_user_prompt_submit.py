"""Differential: UserPromptSubmit (prompt anchor, exploration reset, status, transcript path, quota advice) against v9."""
import json

import pytest

from hooks.hookkit import Duo, needs_v9

pytestmark = needs_v9

PROMPTS = ["hola, qué tal", "/odd-status", "!ls", "", "   ", "x" * 500, "line one\nline two", "  padded  ", "emoji \U0001f600 end", "a b c", 5, None, "tab\tsep", '"quoted" prompt', "\U0001f600" * 90]


@pytest.mark.parametrize("n", range(len(PROMPTS)))
def test_prompt_anchor_matches_v9(tmp_path, n):
    d = Duo(tmp_path)
    inp = {"session_id": "s1", "cwd": "/w/p"}
    if PROMPTS[n] is not None:
        inp["prompt"] = PROMPTS[n]
    d.run("UserPromptSubmit", json.dumps(inp, ensure_ascii=False))
    d.same_tree(f"prompt {n}")


def test_exploration_reset_transcript_path_and_quota_advice_match_v9(tmp_path):
    d = Duo(tmp_path)
    for _ in range(4):
        d.run("PostToolUse", {"session_id": "s1", "tool_name": "Read", "tool_response": "x"})
    t = d.v9.work / "t.jsonl"
    d.each(lambda sb: (sb.work / "t.jsonl").write_text("{}\n"))
    d.run("UserPromptSubmit", lambda i, sb: {"session_id": "s1", "prompt": "otro", "transcript_path": str(sb.work / "t.jsonl")})
    d.run("StopFailure", {"session_id": "s1", "error": "rate_limit"})
    d.run("UserPromptSubmit", {"session_id": "s1", "prompt": "sigue"})
    d.run("UserPromptSubmit", {"session_id": "s1", "prompt": "sigue"})
    d.run("UserPromptSubmit", {"prompt": "no session"})
    d.same_tree("state after the turn")
