"""Differential: whole lifecycles (SessionStart ... Stop ... SessionEnd) in order against v9: every output and the final data tree must match."""
from hooks.hookkit import Duo, needs_v9

pytestmark = needs_v9


def test_a_full_session_matches_v9(tmp_path):
    d = Duo(tmp_path)
    steps = [
        ("SessionStart", {"session_id": "s1", "cwd": "/work/my-proj", "source": "startup"}),
        ("UserPromptSubmit", {"session_id": "s1", "cwd": "/work/my-proj", "prompt": "hola, qué tal"}),
        ("PreToolUse", {"session_id": "s1", "tool_name": "Edit", "tool_input": {"file_path": "/x"}}),
        ("PostToolUse", {"session_id": "s1", "tool_name": "Read", "tool_response": "x"}),
        ("SubagentStart", {"session_id": "s1", "agent_id": "a1", "agent_type": "odd-worker"}),
        ("SubagentStop", {"session_id": "s1", "agent_id": "a1"}),
        ("StopFailure", {"session_id": "s1", "error": "rate_limit", "error_details": "429"}),
        ("UserPromptSubmit", {"session_id": "s1", "prompt": "sigue"}),
        ("Stop", {"session_id": "s1", "cwd": "/work/my-proj", "stop_hook_active": False}),
        ("SessionStart", {"session_id": "s2", "cwd": "/w/q", "source": "resume"}),
        ("SessionEnd", {"session_id": "s1", "cwd": "/work/my-proj", "reason": "prompt_input_exit"}),
        ("SessionEnd", {"session_id": "s2", "reason": "clear"}),
    ]
    for event, inp in steps:
        d.run(event, inp)
    d.same_tree("lifecycle")
    from hooks.hookkit import tree

    assert len(tree(d.py.data)) > 8, "the comparison is not vacuous"


def test_hook_failures_with_a_blocked_status_dir_match_v9(tmp_path):
    d = Duo(tmp_path)
    d.each(lambda sb: (sb.data.mkdir(parents=True), (sb.data / "status").write_text("not a dir")))
    for e in ("Stop", "StopFailure", "SessionEnd", "UserPromptSubmit", "SessionStart"):
        d.run(e, {"session_id": "s1", "cwd": "/w/p", "prompt": "x", "error": "rate_limit"})
    d.same_tree("blocked status dir")
