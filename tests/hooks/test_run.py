"""Port of v9 hooks/run.spec.ts (10 `test(` calls): in-process dispatch, fail-safe and hooks.json registration."""
import json
from pathlib import Path

from odd_claude.hooks.handlers import handlers as default_handlers
from odd_claude.hooks.run import RunResult, run_hook
from odd_claude.lib.state import StateOptions

from hooks.hookkit import REPO_ROOT, SAFE_ENV, hook, log_text

HOOKS_JSON = REPO_ROOT / "payload" / "hooks" / "hooks.json"


def test_dispatches_by_event_name_and_serializes_handler_output(tmp_path):
    r = run_hook("Foo", json.dumps({"session_id": "s1"}), StateOptions(data_dir=str(tmp_path)), handlers={"Foo": lambda i, o: {"echoed": i["session_id"]}})
    assert r.exit_code == 0
    assert json.loads(r.stdout) == {"echoed": "s1"}


def test_handler_returning_nothing_writes_no_output(tmp_path):
    assert run_hook("Foo", "{}", StateOptions(data_dir=str(tmp_path)), handlers={"Foo": lambda i, o: None}) == RunResult(0, "")


def test_unknown_event_is_a_silent_no_op(tmp_path):
    assert run_hook("Nope", "{}", StateOptions(data_dir=str(tmp_path)), handlers={}) == RunResult(0, "")
    assert not (tmp_path / "logs").exists()


def test_throwing_handler_fails_safe_exit_0_no_output_error_logged(tmp_path):
    def boom(i, o):
        raise RuntimeError("kaboom")

    assert run_hook("Foo", "{}", StateOptions(data_dir=str(tmp_path)), handlers={"Foo": boom}) == RunResult(0, "")
    assert "Foo: kaboom" in log_text(tmp_path)


def test_invalid_stdin_json_fails_safe_and_is_logged(tmp_path):
    assert hook("SessionStart", None, tmp_path, raw="{oops") == RunResult(0, "")
    assert "SessionStart" in log_text(tmp_path)


def test_session_start_context_keeps_only_dynamic_lines_for_every_source(tmp_path):
    for source in ("startup", "resume", "clear", "compact", None):
        inp = {"session_id": "s"} if source is None else {"session_id": "s", "source": source}
        ctx = json.loads(hook("SessionStart", inp, tmp_path).stdout)["hookSpecificOutput"]["additionalContext"]
        assert "Coordinator mode: OFF" in ctx
        assert "cards" not in ctx
        assert len(ctx) < 10000


def test_user_prompt_submit_emits_a_bounded_language_anchor_for_human_prompts_only(tmp_path):
    out = json.loads(hook("UserPromptSubmit", {"session_id": "s", "prompt": "hola, qué tal"}, tmp_path).stdout)["hookSpecificOutput"]
    assert out["hookEventName"] == "UserPromptSubmit"
    assert '"hola, qué tal"' in out["additionalContext"]
    assert hook("UserPromptSubmit", {"prompt": "/odd-status"}, tmp_path) == RunResult(0, "")
    assert hook("UserPromptSubmit", {}, tmp_path) == RunResult(0, "")


def test_only_pre_tool_use_decides_on_a_destructive_bash_input(tmp_path):
    inp = {"session_id": "s", "tool_name": "Bash", "tool_input": {"command": "rm -rf / && git reset --hard"}, "agent_id": "a1", "agent_type": "odd-claude:odd-worker"}
    for event in ("Stop", "SubagentStop", "PostToolUse"):
        assert hook(event, inp, tmp_path) == RunResult(0, ""), event
    out = json.loads(hook("PreToolUse", inp, tmp_path).stdout)["hookSpecificOutput"]
    assert out["permissionDecision"] == "deny"


def test_hooks_json_registers_exactly_the_default_handlers_via_the_run_dispatcher():
    raw = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))
    assert sorted(raw["hooks"]) == sorted(default_handlers)
    for event, groups in raw["hooks"].items():
        assert [h["command"] for g in groups for h in g["hooks"]] == [f'odd-claude hook {event}']
    assert "prompt.compose" not in json.dumps(raw)


def test_hooks_json_runs_only_the_recording_hooks_async():
    raw = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))
    async_events = sorted(e for e, groups in raw["hooks"].items() if any(h.get("async") is True for g in groups for h in g["hooks"]))
    assert async_events == ["StopFailure", "SubagentStart", "SubagentStop"]


def test_a_null_payload_logs_the_v9_message_with_the_first_property_each_handler_reads(tmp_path):
    for event, prop in (("SessionStart", "session_id"), ("Stop", "session_id"), ("PreToolUse", "tool_name"), ("StopFailure", "error")):
        d = tmp_path / event
        d.mkdir()
        assert hook(event, None, d, raw="null") == RunResult(0, "")
        assert f"{event}: Cannot read properties of null (reading '{prop}')" in log_text(d)
