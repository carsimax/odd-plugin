"""Differential: PostToolUse (exploration counter, bytes threshold, main-thread rule, coordinator mode, context backstop) against v9."""
import json

import pytest
from odd_claude.lib.context import write_delegation_mode
from odd_claude.lib.state import StateOptions

from hooks.hookkit import Duo, needs_v9

pytestmark = needs_v9


def read(**extra):
    return {"session_id": "s1", "tool_name": "Read", "tool_input": {"file_path": "/x"}, "tool_response": "small", **extra}


def usage(n):
    return {"type": "assistant", "message": {"usage": {"input_tokens": 2, "cache_creation_input_tokens": 0, "cache_read_input_tokens": n - 2, "output_tokens": 5}}}


def write_t(sb, name, lines):
    (sb.work / name).write_text("".join(json.dumps(x, separators=(",", ":")) + "\n" for x in lines))


def test_counter_notice_and_reset_match_v9(tmp_path):
    d = Duo(tmp_path)
    for _ in range(6):
        d.run("PostToolUse", read())
    d.run("UserPromptSubmit", {"session_id": "s1", "prompt": "/odd-status"})
    for _ in range(5):
        d.run("PostToolUse", read())
    d.same_tree("counters")


def test_bytes_threshold_and_response_shapes_match_v9(tmp_path):
    d = Duo(tmp_path)
    d.run("PostToolUse", read(tool_response={"file": {"content": "a" * 40_000}}))
    d.run("PostToolUse", read(tool_response=[{"type": "text", "text": "é" * 10}]))
    for shape in (None, 5, True, {"a": {"b": ["xx", {"c": "yyy"}]}}, [["nested", ["deep"]]], "\U0001f600" * 3):
        d.run("PostToolUse", read(session_id="s2", tool_response=shape))
    d.same_tree("bytes")


def test_tool_names_main_thread_and_malformed_inputs_match_v9(tmp_path):
    d = Duo(tmp_path)
    for name in ("Read", "Grep", "Glob", "WebFetch", "WebSearch", "mcp__codegraph__codegraph_explore", "Bash", "Edit", "Agent", "mcp__other__thing", "mcp__codegraphx__a", "mcp__plugin_odd-claude_codegraph__codegraph_query"):
        d.run("PostToolUse", {"session_id": "s1", "tool_name": name, "tool_response": "x"})
    for extra in ({"agent_id": "a1", "agent_type": "odd-explore"}, {"agent_type": "odd-explore"}, {"agent_id": ""}, {"agent_id": 0}, {"agent_id": 1}, {"agent_id": False}, {"agent_id": []}):
        d.run("PostToolUse", read(**extra))
    for stdin in ("[]", "null", '{"session_id":"s1"}', '{"tool_name":"Read"}', '{"session_id":"s1","tool_name":5}', '{"session_id":"","tool_name":"Read"}'):
        d.run("PostToolUse", stdin)
    d.same_tree("tools")


def test_organic_mode_matches_v9(tmp_path):
    d = Duo(tmp_path)
    d.each(lambda sb: write_delegation_mode("organic", StateOptions(data_dir=str(sb.data))))
    for _ in range(8):
        d.run("PostToolUse", read())
    d.each(lambda sb: write_t(sb, "t.jsonl", [usage(200_000)]))
    d.run("PostToolUse", lambda i, sb: read(transcript_path=str(sb.work / "t.jsonl")))
    d.same_tree("organic")


def test_context_backstop_matches_v9(tmp_path):
    d = Duo(tmp_path)
    d.each(lambda sb: write_t(sb, "hi.jsonl", [usage(160_000)]))
    d.each(lambda sb: write_t(sb, "lo.jsonl", [usage(160_000), usage(20_000)]))
    d.each(lambda sb: write_t(sb, "five.jsonl", [usage(5_000)]))
    d.each(lambda sb: (sb.work / "big.jsonl").write_text('{"type":"user","message":"' + "a" * 700_000 + '"}\n'))
    d.each(lambda sb: (sb.work / "old.jsonl").write_text(json.dumps(usage(999_999), separators=(",", ":")) + "\n" + "p" * 640_000 + "\n"))
    d.each(lambda sb: write_t(sb, "secret.jsonl", [{"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "SECRET_X"}], "usage": usage(160_000)["message"]["usage"]}}]))
    t = lambda name: (lambda i, sb: {"session_id": "s1", "tool_name": "Bash", "tool_response": "x", "transcript_path": str(sb.work / name)})  # noqa: E731
    for name in ("hi.jsonl", "hi.jsonl", "lo.jsonl", "hi.jsonl", "five.jsonl", "big.jsonl", "old.jsonl", "nope.jsonl"):
        d.run("PostToolUse", t(name))
    d.run("PostToolUse", {"session_id": "s1", "tool_name": "Bash", "transcript_path": 5})
    d.run("PostToolUse", t("five.jsonl"), extra_env={"ODD_CLAUDE_CONTEXT_BACKSTOP_TOKENS": "1000"})
    d.run("PostToolUse", t("five.jsonl"), extra_env={"ODD_CLAUDE_CONTEXT_BACKSTOP_TOKENS": "bogus"})
    d.run("PostToolUse", t("secret.jsonl"))
    d.same_tree("backstop")


def test_a_newer_schema_state_file_survives_like_in_v9(tmp_path):
    d = Duo(tmp_path)
    raw = json.dumps({"version": 2, "sessionId": "v", "data": {"keep": 1}}, separators=(",", ":"))

    def seed(sb):
        (sb.data / "sessions").mkdir(parents=True)
        (sb.data / "sessions" / "v.json").write_text(raw)

    d.each(seed)
    d.run("PostToolUse", {"session_id": "v", "tool_name": "Read", "tool_response": "x"})
    d.same_tree("newer schema")
    assert (d.py.data / "sessions" / "v.json").read_text() == raw
