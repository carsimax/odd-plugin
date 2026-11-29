"""Port of v9 hooks/post-tool-use.spec.ts (15 `test(` calls): exploration counter, notice and context backstop through the dispatcher."""
import json
import re
import tempfile
from pathlib import Path

from odd_claude.lib.context import write_delegation_mode
from odd_claude.lib.state import StateOptions, read_session_state

from hooks.hookkit import SILENT, hook, pair


def post(data, inp, env=None):
    return hook("PostToolUse", {"session_id": "s1", "hook_event_name": "PostToolUse", **inp}, data, env=env)


def read(**extra):
    return {"tool_name": "Read", "tool_input": {"file_path": "/x"}, "tool_response": "small", **extra}


def ctx_of(r) -> str:
    return json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]


def lookups(data, sid="s1") -> int:
    return read_session_state(sid, StateOptions(data_dir=str(data)))["exploration"]["lookups"]


def transcript(dir_, lines, name="t.jsonl") -> str:
    p = Path(dir_) / name
    p.write_text("".join(json.dumps(line, separators=(",", ":")) + "\n" for line in lines), encoding="utf-8")
    return str(p)


def usage_line(n):
    return {"type": "assistant", "message": {"usage": {"input_tokens": 2, "cache_creation_input_tokens": 0, "cache_read_input_tokens": n - 2, "output_tokens": 5}}}


def test_counter_increments_per_exploration_call_and_stays_silent_up_to_3_small_lookups(tmp_path):
    for i in range(1, 4):
        assert pair(post(tmp_path, read())) == SILENT
        assert lookups(tmp_path) == i


def test_4th_lookup_emits_one_notice_then_stays_silent_in_the_turn(tmp_path):
    write_delegation_mode("full", StateOptions(data_dir=str(tmp_path)))
    for _ in range(3):
        post(tmp_path, read())
    r = post(tmp_path, read())
    assert r.exit_code == 0
    out = json.loads(r.stdout)
    assert list(out) == ["hookSpecificOutput"]
    assert out["hookSpecificOutput"]["hookEventName"] == "PostToolUse"
    assert "Exploration budget: 4 tracked lookups" in out["hookSpecificOutput"]["additionalContext"]
    assert "parallel odd-explore subagents" in out["hookSpecificOutput"]["additionalContext"]
    assert "odd-claude:" not in out["hookSpecificOutput"]["additionalContext"]
    assert pair(post(tmp_path, read())) == SILENT
    assert pair(post(tmp_path, read())) == SILENT


def test_bytes_threshold_fires_on_a_single_big_result(tmp_path):
    write_delegation_mode("full", StateOptions(data_dir=str(tmp_path)))
    assert pair(post(tmp_path, read(tool_response={"file": {"content": "a" * 40_000}}))) == SILENT
    r = post(tmp_path, read(tool_response=[{"type": "text", "text": "é" * 10}]))
    assert "Exploration budget: 2 tracked lookups and 40,020 UTF-8 text bytes" in ctx_of(r)


def test_user_prompt_submit_resets_the_counters_so_the_notice_can_fire_again(tmp_path):
    write_delegation_mode("full", StateOptions(data_dir=str(tmp_path)))
    for _ in range(4):
        post(tmp_path, read())
    hook("UserPromptSubmit", {"session_id": "s1", "prompt": "/odd-status"}, tmp_path)
    assert read_session_state("s1", StateOptions(data_dir=str(tmp_path)))["exploration"] == {"lookups": 0, "bytes": 0, "notified": False}
    for _ in range(3):
        assert post(tmp_path, read()).stdout == ""
    assert "Exploration budget" in ctx_of(post(tmp_path, read()))


def test_tracks_the_exploration_tools_and_the_global_codegraph_mcp_name_and_ignores_others(tmp_path):
    names = ["Read", "Grep", "Glob", "WebFetch", "WebSearch", "mcp__codegraph__codegraph_explore"]
    for tool_name in names:
        post(tmp_path, {"tool_name": tool_name, "tool_response": "x"})
    for tool_name in ["Bash", "Edit", "Agent", "mcp__other__thing", "mcp__codegraphx__a", "mcp__plugin_odd-claude_codegraph__codegraph_query"]:
        post(tmp_path, {"tool_name": tool_name, "tool_response": "x"})
    assert lookups(tmp_path) == len(names)


def test_main_thread_only_agent_id_calls_neither_count_nor_notify(tmp_path):
    for _ in range(6):
        assert post(tmp_path, read(agent_id="a1", agent_type="odd-explore")).stdout == ""
    assert "exploration" not in read_session_state("s1", StateOptions(data_dir=str(tmp_path)))
    post(tmp_path, read(agent_type="odd-explore"))
    assert lookups(tmp_path) == 1


def test_coordinator_off_organic_emits_no_exploration_notice(tmp_path):
    write_delegation_mode("organic", StateOptions(data_dir=str(tmp_path)))
    for _ in range(8):
        assert post(tmp_path, read()).stdout == ""


def test_malformed_or_incomplete_input_yields_no_output_and_exit_0(tmp_path):
    for stdin in ("{oops", "", "[]", "null", '{"session_id":"s1"}', '{"tool_name":"Read"}', '{"session_id":"s1","tool_name":5}'):
        assert pair(hook("PostToolUse", None, tmp_path, raw=stdin)) == SILENT, stdin


def test_context_backstop_real_usage_past_150k_emits_one_advisory_per_session(tmp_path):
    t = transcript(tmp_path, [usage_line(10_000), usage_line(160_000)])
    r = post(tmp_path, {"tool_name": "Bash", "tool_response": "x", "transcript_path": t})
    assert re.search(r"Context backstop: .*160,000 tokens.*150,000-token backstop.*delegate the next bounded unit", ctx_of(r))
    assert post(tmp_path, {"tool_name": "Bash", "tool_response": "x", "transcript_path": t}).stdout == ""
    assert post(tmp_path, read(transcript_path=t)).stdout == ""


def test_context_backstop_below_threshold_is_silent_and_re_arms_after_a_drop(tmp_path):
    hi = transcript(tmp_path, [usage_line(160_000)])
    assert "Context backstop" in post(tmp_path, {"tool_name": "Bash", "transcript_path": hi}).stdout
    lo = transcript(tmp_path, [usage_line(160_000), usage_line(20_000)], "lo.jsonl")
    assert post(tmp_path, {"tool_name": "Bash", "transcript_path": lo}).stdout == ""
    assert "Context backstop" in post(tmp_path, {"tool_name": "Bash", "transcript_path": hi}).stdout


def test_context_backstop_threshold_is_overridable_by_env_and_a_missing_transcript_is_silent(tmp_path):
    t = transcript(tmp_path, [usage_line(5_000)])
    assert post(tmp_path, {"tool_name": "Bash", "transcript_path": t}).stdout == ""
    assert "5,000 tokens" in ctx_of(post(tmp_path, {"tool_name": "Bash", "transcript_path": t}, {"ODD_CLAUDE_CONTEXT_BACKSTOP_TOKENS": "1000"}))
    with tempfile.TemporaryDirectory() as other:
        assert post(other, {"tool_name": "Bash", "transcript_path": str(tmp_path / "nope.jsonl")}).stdout == ""
    assert post(tmp_path, {"tool_name": "Bash", "transcript_path": 5}).stdout == ""


def test_context_backstop_without_usage_lines_nothing_is_estimated_and_nothing_fires(tmp_path):
    p = tmp_path / "big.jsonl"
    p.write_text('{"type":"user","message":"' + "a" * 700_000 + '"}\n')
    assert post(tmp_path, {"tool_name": "Bash", "transcript_path": str(p)}).stdout == ""


def test_backstop_and_exploration_notices_combine_in_one_context_organic_keeps_only_the_backstop(tmp_path):
    write_delegation_mode("full", StateOptions(data_dir=str(tmp_path)))
    t = transcript(tmp_path, [usage_line(200_000)])
    for _ in range(3):
        post(tmp_path, read())
    both = ctx_of(post(tmp_path, read(transcript_path=t)))
    assert "Exploration budget" in both
    assert "Context backstop" in both
    with tempfile.TemporaryDirectory() as d2:
        write_delegation_mode("organic", StateOptions(data_dir=d2))
        only = ctx_of(post(d2, read(transcript_path=t)))
        assert "Exploration budget" not in only
        assert "single small edits and state checks stay inline" in only


def test_backstop_reads_only_the_transcript_tail_an_old_usage_line_is_not_used(tmp_path):
    p = tmp_path / "big.jsonl"
    p.write_text(json.dumps(usage_line(999_999), separators=(",", ":")) + "\n" + "p" * 640_000 + "\n")
    assert post(tmp_path, {"tool_name": "Bash", "tool_response": "x", "transcript_path": str(p)}).stdout == ""


def test_backstop_never_leaks_transcript_content_into_the_notice(tmp_path):
    t = transcript(tmp_path, [
        {"type": "user", "message": {"role": "user", "content": "SECRET_X"}},
        {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "SECRET_X"}], "usage": usage_line(160_000)["message"]["usage"]}},
    ])
    r = post(tmp_path, {"tool_name": "Bash", "tool_response": "x", "transcript_path": t})
    assert "Context backstop" in ctx_of(r)
    assert "SECRET_X" not in r.stdout
