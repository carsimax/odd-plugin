"""Port of eval.spec.ts: the eval runner against a fake `claude` (no model, no network); odd-claude is installed by a recorder, plus once by the real installer into the run's private dirs."""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from bench.odd_bench.cli import repo_root
from bench.odd_bench.eval.argv import build_claude_argv
from bench.odd_bench.eval.cli import main, parse_args
from bench.odd_bench.eval.fixtures import FAKE_INSTALL_LOG, good_stream, install_fake_claude, make_fake_install, make_task, write_script
from bench.odd_bench.eval.install import InstallContext, install_odd, installer_argv, installer_source_error
from bench.odd_bench.eval.isolation import build_run_env, has_auth_env, prepare_isolation, run_dirs
from bench.odd_bench.eval.report import render_report
from bench.odd_bench.eval import runner as eval_runner
from bench.odd_bench.eval.runner import RUN_SCHEMA, SKILLS_INSTALLER_REQUIRED, EvalOptions, plan_runs, run_eval, run_one
from bench.odd_bench.eval.stats import summarize
from bench.odd_bench.eval.stream import parse_stream
from bench.odd_bench.eval.tasks import load_tasks

SANDBOX = {"sandbox": {"enabled": True, "autoAllowBashIfSandboxed": True, "allowUnsandboxedCommands": False, "failIfUnavailable": True}}


def log_of(f):
    p = Path(f)
    return [json.loads(l) for l in p.read_text().split("\n") if l] if p.exists() else []


def setup(tmp_path, plan=None, task_over=None, fail_install=False):
    root, tasks_dir, log = tmp_path, tmp_path / "tasks", tmp_path / "calls.log"
    make_task(str(tasks_dir), "t1", **(task_over or {}))
    claude_bin = install_fake_claude(str(root), {"logFile": str(log), "stdout": good_stream(), "proof": {}, **(plan or {})})
    opts = EvalOptions(
        tasks=load_tasks(str(tasks_dir)), arms=["none", "coord-on", "coord-off"], trials=1, source_dir=str(root / "source"), claude_bin=claude_bin, model="opus",
        max_budget_usd=1, max_turns=5, total_budget_usd=70, out_dir=str(root / "out"), install_odd=make_fake_install(str(root), fail_install),
        base_env={"PATH": os.environ["PATH"], "TMPDIR": os.environ.get("TMPDIR"), "ANTHROPIC_API_KEY": "k", "SECRET_PARENT_VAR": "leak", "CLAUDE_CONFIG_DIR": "/real/.claude", "CLAUDE_PLUGIN_DATA": "/real/data"},
    )
    return root, tasks_dir, log, opts


# ---- argv ----

BASE = dict(prompt="P", model="opus", max_turns=9, max_budget_usd=1.5)


def test_argv_none_arm_no_plugin_dir_never_bare_nor_a_bypass_flag():
    a = build_claude_argv(arm="none", **BASE)
    assert "--plugin-dir" not in a and "--bare" not in a and not any("dangerously" in x.lower() or "bypass" in x.lower() for x in a)
    for flag, want in (("--permission-mode", "dontAsk"), ("--setting-sources", ""), ("--max-turns", "9"), ("--max-budget-usd", "1.5"), ("--allowedTools", "Agent,Read,Edit,Write,Glob,Grep,Bash")):
        assert a[a.index(flag) + 1] == want, flag
    assert a[-1] == "P" and "--no-session-persistence" in a and "--verbose" in a


def test_argv_coord_arms_load_user_settings_and_carry_the_sandbox_only():
    for arm in ("coord-on", "coord-off"):
        a = build_claude_argv(arm=arm, **BASE)
        assert "--plugin-dir" not in a and "--bare" not in a
        assert a[a.index("--setting-sources") + 1] == "user"
        assert json.loads(a[a.index("--settings") + 1]) == SANDBOX


def test_argv_every_arm_plain_bash_extra_tools_kept_one_settings_with_the_native_sandbox():
    for arm in ("none", "coord-on", "coord-off", "skills"):
        a = build_claude_argv(arm=arm, extra_tools=["WebFetch"], **BASE)
        assert a[a.index("--allowedTools") + 1].split(",") == ["Agent", "Read", "Edit", "Write", "Glob", "Grep", "Bash", "WebFetch"]
        assert a.count("--settings") == 1
        s = json.loads(a[a.index("--settings") + 1])
        assert s["sandbox"] == SANDBOX["sandbox"] and list(s) == ["sandbox"]


# ---- isolation ----

def test_isolation_env_is_built_from_scratch_with_private_dirs_and_delegation_state_per_arm(tmp_path):
    d = run_dirs(str(tmp_path / "a"))
    base = {"PATH": "/bin", "ANTHROPIC_API_KEY": "k", "SECRET_PARENT_VAR": "x", "CLAUDE_CONFIG_DIR": "/real", "CLAUDE_PLUGIN_DATA": "/real/d", "CLAUDE_CODE_PLUGIN_DIRS": "/x", "HOME": "/Users/real"}
    prepare_isolation(d, "coord-on")
    env = build_run_env(base, d, "coord-on")
    assert env["HOME"] == d.home and env["CLAUDE_CONFIG_DIR"] == d.config and env["ODD_CLAUDE_HOME"] == d.odd_home and "CLAUDE_PLUGIN_DATA" not in env
    assert env["ANTHROPIC_API_KEY"] == "k" and "SECRET_PARENT_VAR" not in env and "CLAUDE_CODE_PLUGIN_DIRS" not in env
    assert d.odd_home.startswith(str(tmp_path)) and d.config.startswith(str(tmp_path)) and d.data_dir == os.path.join(d.odd_home, "data")
    assert json.loads(Path(d.data_dir, "delegation.json").read_text()) == {"version": 1, "sessionId": "delegation", "data": {"mode": "full"}}
    d2 = run_dirs(str(tmp_path / "b"))
    prepare_isolation(d2, "coord-off")
    assert json.loads(Path(d2.data_dir, "delegation.json").read_text())["data"]["mode"] == "organic"
    d3 = run_dirs(str(tmp_path / "c"))
    prepare_isolation(d3, "none")
    assert not os.path.exists(d3.data_dir)
    assert "ODD_CLAUDE_HOME" not in build_run_env(base, d3, "none") and "CLAUDE_PLUGIN_DATA" not in build_run_env(base, d3, "none")


def test_has_auth_env():
    assert has_auth_env({}) is False
    assert has_auth_env({"CLAUDE_CODE_OAUTH_TOKEN": "t"}) is True


def test_a_run_never_sees_the_parents_config_dirs_and_seeds_the_arm_state_only_in_its_own_dir(tmp_path):
    _, _, log, opts = setup(tmp_path)
    run_eval(opts)
    calls = log_of(log)
    assert len(calls) == 3
    for c in calls:
        assert c["env"]["CLAUDE_CONFIG_DIR"] != "/real/.claude" and c["env"]["HOME"] != os.environ.get("HOME")
        assert c["env"]["SECRET_PARENT_VAR"] is None and c["env"]["ANTHROPIC_API_KEY"] == "k"
    by_arm = {("none" if c["delegation"] is None else "on" if json.loads(c["delegation"])["data"]["mode"] == "full" else "off"): c for c in calls}
    assert sorted(by_arm) == ["none", "off", "on"]
    assert by_arm["none"]["delegation"] is None and by_arm["none"]["env"]["CLAUDE_PLUGIN_DATA"] is None and by_arm["none"]["env"]["ODD_CLAUDE_HOME"] is None
    assert not os.path.exists(by_arm["on"]["env"]["CLAUDE_CONFIG_DIR"]), "workspace and private dirs are removed afterwards"


# ---- stream parsing ----

def test_stream_good_stream():
    p = parse_stream(good_stream(0.5))
    assert (p["cost_usd"], p["num_turns"], p["duration_ms"], p["subagents"]) == (0.5, 7, 1234, 1)
    assert p["tokens"] == {"input": 11, "output": 22, "cache_read": 33, "cache_creation": 44, "total": 110}
    assert p["tokens_by_model"]["claude-haiku"]["total"] == 10 and p["result_found"] is True and p["is_error"] is False


def test_stream_partial_result_missing_fields_are_null():
    p = parse_stream(json.dumps({"type": "result", "subtype": "error_max_turns"}) + "\n")
    assert p["result_found"] is True and p["cost_usd"] is None and p["tokens"] is None and p["num_turns"] is None and p["result_subtype"] == "error_max_turns" and p["subagents"] == 0


def test_stream_malformed_and_empty_input_never_raises():
    p = parse_stream('not json\n{"type":"result","total_cost_usd":"x","modelUsage":[1],"num_turns":null}\n[1]\n')
    assert p["malformed_lines"] == 2 and p["cost_usd"] is None and p["tokens"] is None
    assert parse_stream("")["result_found"] is False


def test_stream_observed_delegation_mode_comes_from_system_messages_only():
    assert parse_stream(json.dumps({"type": "system", "output": "Delegation mode: organic"}) + "\n")["observed_delegation"] == "organic"
    hook = json.dumps({"type": "system", "subtype": "hook_response", "hook_name": "SessionStart:startup", "output": "ctx\nDelegation mode: full\nx"})
    assert parse_stream(hook + "\n")["observed_delegation"] == "full"
    assert parse_stream(json.dumps({"type": "assistant", "message": "Delegation mode: full"}) + "\n")["observed_delegation"] is None


def test_stream_init_message_observed_plugins_output_style_agents_and_skills():
    init = json.dumps({"type": "system", "subtype": "init", "plugins": [{"name": "odd-claude", "path": "/p", "source": "odd-claude@inline"}, {"name": "x", "source": "x@y"}, 7], "output_style": "odd-claude:odd", "agents": ["odd-worker", 3], "skills": ["a"]})
    p = parse_stream(init + "\n")
    assert p["observed_plugins"] == ["odd-claude@inline", "x@y"] and p["observed_output_style"] == "odd-claude:odd" and p["observed_agents"] == ["odd-worker"] and p["observed_skills"] == ["a"]
    none = parse_stream(good_stream())
    assert none["observed_plugins"] is None and none["observed_output_style"] is None


def test_stream_counts_permission_denials_null_when_absent_or_not_an_array():
    assert parse_stream(good_stream(0.5, [{"tool": "Bash"}, {"tool": "Edit"}]))["permission_denials"] == 2
    assert parse_stream(good_stream())["permission_denials"] is None
    assert parse_stream(json.dumps({"type": "result", "permission_denials": "x"}) + "\n")["permission_denials"] is None


# ---- grading ----

def test_hidden_tests_fail_when_the_agent_did_nothing(tmp_path):
    _, _, _, opts = setup(tmp_path)
    rec = run_one(plan_runs(opts.tasks, ["none"], 1)[0], opts)
    assert rec["passed"] is False and rec["grade_exit_code"] != 0 and rec["status"] == "ok" and rec["visible_tests_modified"] is False
    assert (rec["schema"], rec["cost_usd"], rec["subagents"], rec["tokens"]["total"]) == (RUN_SCHEMA, 0.5, 1, 110)
    assert RUN_SCHEMA == "odd-claude.eval-run/v1"


def test_hidden_tests_pass_when_the_agent_fixed_the_code_and_test_change_comparison_rules(tmp_path):
    _, _, _, opts = setup(tmp_path)
    opts.claude_bin = write_script(str(tmp_path / "fake-fix"), f'import os, sys\nos.makedirs("src", exist_ok=True)\nopen("src/value.txt", "w").write("fixed")\nsys.stdout.write({good_stream()!r})\n')
    rec = run_one(plan_runs(opts.tasks, ["none"], 1)[0], opts)
    assert rec["passed"] is True and rec["visible_tests_modified"] is False
    assert eval_runner.tests_modified({"a.test.js": "1"}, {"a.test.js": "2"}) is True
    assert eval_runner.tests_modified({"a.test.js": "1"}, {}) is True
    assert eval_runner.tests_modified({"a.test.js": "1"}, {"a.test.js": "1", "b.test.js": "9"}) is False


def test_an_agent_edit_to_a_visible_test_is_flagged_end_to_end(tmp_path):
    _, _, _, opts = setup(tmp_path)
    opts.claude_bin = write_script(str(tmp_path / "fake-edit"), f'import sys\nopen("test/visible.test.js", "w").write("changed")\nsys.stdout.write({good_stream()!r})\n')
    rec = run_one(plan_runs(opts.tasks, ["none"], 1)[0], opts)
    assert rec["visible_tests_modified"] is True and rec["passed"] is False


def test_a_nonzero_exit_without_a_result_is_an_error_record_not_a_crash(tmp_path):
    _, _, _, opts = setup(tmp_path, {"stdout": "garbage\n", "exitCode": 3})
    rec = run_one(plan_runs(opts.tasks, ["none"], 1)[0], opts)
    assert (rec["status"], rec["cost_usd"], rec["exit_code"], rec["passed"]) == ("error", None, 3, False)


def test_timeout_is_recorded(tmp_path):
    _, _, _, opts = setup(tmp_path, {"sleepMs": 5000}, {"timeout_s": 0.3})
    rec = run_one(plan_runs(opts.tasks, ["none"], 1)[0], opts)
    assert rec["status"] == "timeout" and rec["timed_out"] is True


def test_hidden_tests_are_graded_from_the_workspace_hidden_dir(tmp_path):
    _, tasks_dir, _, opts = setup(tmp_path, task_over={"grade": f"{sys.executable} -c \"import sys; sys.path.insert(0, '.'); from hidden.check import ok; sys.exit(0 if ok else 1)\""})
    Path(tasks_dir, "t1", "hidden", "check.py").write_text("from src.x import x\nok = x == 1\n")
    opts.tasks = load_tasks(str(tasks_dir))
    opts.claude_bin = write_script(str(tmp_path / "fake-x"), f'import os, sys\nos.makedirs("src", exist_ok=True)\nopen("src/x.py", "w").write("x = 1\\n")\nsys.stdout.write({good_stream()!r})\n')
    rec = run_one(plan_runs(opts.tasks, ["none"], 1)[0], opts)
    assert rec["grade_exit_code"] == 0 and rec["passed"] is True


# ---- installed arms, proof ----

def arm_of(c):
    return "none" if c["delegation"] is None else "coord-on" if json.loads(c["delegation"])["data"]["mode"] == "full" else "coord-off"


def test_each_installed_arm_run_installs_odd_claude_from_the_checkout_into_its_own_isolated_dirs_never_the_real_home(tmp_path):
    root, _, log, opts = setup(tmp_path)
    opts.base_env = {**opts.base_env, "HOME": "/Users/real", "ODD_CLAUDE_HOME": "/real/.odd-claude"}
    out = run_eval(opts)
    calls, sessions = log_of(root / FAKE_INSTALL_LOG), log_of(log)
    assert len(calls) == 2, "one install per coord-on / coord-off run, none for arm none"
    for c in calls:
        assert c["source"] == str(root / "source")
        for d in (c["CLAUDE_CONFIG_DIR"], c["ODD_CLAUDE_HOME"], c["HOME"]):
            assert os.path.isabs(d) and not d.startswith(("/real", "/Users/real"))
        assert os.path.dirname(c["ODD_CLAUDE_HOME"]) == os.path.dirname(c["CLAUDE_CONFIG_DIR"]), "same run root"
    assert calls[0]["CLAUDE_CONFIG_DIR"] != calls[1]["CLAUDE_CONFIG_DIR"]
    for c in sessions:
        assert "--plugin-dir" not in c["argv"]
        assert c["installed"]["agents"] == (None if arm_of(c) == "none" else ["odd-worker.md"])
    mcp = log_of(str(log) + ".mcp")
    assert len(mcp) == 2
    for m in mcp:
        assert any(c["CLAUDE_CONFIG_DIR"] == m["env"]["CLAUDE_CONFIG_DIR"] and c["ODD_CLAUDE_HOME"] == m["env"]["ODD_CLAUDE_HOME"] for c in calls)
        assert m["env"]["HOME"] != "/Users/real"
    for r in out["records"]:
        assert r["odd_installed"] == (r["arm"] != "none") and "plugin_staged" not in r


def test_installed_arms_export_odd_claude_home_never_claude_plugin_data_to_claude(tmp_path):
    _, _, log, opts = setup(tmp_path)
    run_eval(opts)
    for c in (x for x in log_of(log) if arm_of(x) != "none"):
        assert c["env"]["ODD_CLAUDE_HOME"].endswith("odd-claude") and c["env"]["CLAUDE_PLUGIN_DATA"] is None


def test_a_failing_install_is_an_error_record_and_claude_is_never_spawned(tmp_path):
    _, _, log, opts = setup(tmp_path, fail_install=True)
    rec = run_one(plan_runs(opts.tasks, ["coord-on"], 1)[0], opts)
    assert rec["status"] == "error" and "odd-claude install failed: Install files: boom" in rec["error"] and rec["odd_installed"] is False and log_of(log) == []


def test_a_missing_installer_source_is_a_clear_error_naming_what_is_missing(tmp_path):
    msg = installer_source_error(str(tmp_path / "nope"))
    assert msg and "installer source not found at" in msg and "missing pyproject.toml" in msg
    assert installer_source_error(str(repo_root())) is None
    with pytest.raises(RuntimeError, match="installer source not found"):
        install_odd(InstallContext(str(tmp_path / "nope"), run_dirs(str(tmp_path)), {}, "x"))


def test_the_installer_command_is_the_real_cli_pointed_at_the_checkout_with_dependencies_and_status_line_off():
    argv = installer_argv(str(repo_root()))
    assert argv[:5] == [sys.executable, "-m", "odd_claude.cli.main", "install", "--source"] and argv[5] == str(repo_root())
    assert {"--yes", "--no-deps", "--no-statusline", "--keep-builtin-plugins", "--json"} <= set(argv)


@pytest.mark.skipif(shutil.which("uv") is None, reason="the source install builds the checkout's wheel with uv")
def test_the_real_installer_from_this_checkout_installs_into_the_isolated_dirs_only(tmp_path, monkeypatch):
    """The real `odd-claude install --source <repo>` in a sandbox HOME, with the fake claude behind the installer's `claude mcp` calls."""
    monkeypatch.setenv("UV_CACHE_DIR", str(tmp_path / "uv-cache"))  # never the real cache; a cold cache needs the network
    monkeypatch.delenv("UV_OFFLINE", raising=False)
    root, _, log, opts = setup(tmp_path)
    opts.source_dir, opts.arms, opts.install_odd, opts.keep_workspaces = str(repo_root()), ["coord-on"], None, True
    real_home_before = {p: p.exists() for p in (Path.home() / ".odd-claude" / "current",)}
    rec = run_one(plan_runs(opts.tasks, ["coord-on"], 1)[0], opts)
    if rec["status"] == "error" and re.search(r"resolve|network|dns|connect|offline", rec["error"] or "", re.I):
        pytest.skip(f"cold uv cache and no network: {rec['error'][:120]}")
    c = next(x for x in log_of(log) if "-p" in x["argv"])  # the installer's own `claude --version` probe is logged too, before the install
    try:
        assert rec["status"] == "ok", rec["error"]
        assert rec["odd_installed"] is True and c["installed"]["outputStyle"] == "odd" and "odd-worker.md" in c["installed"]["agents"]
        assert json.loads(c["delegation"])["data"]["mode"] == "full"
        settings = json.loads(Path(c["env"]["CLAUDE_CONFIG_DIR"], "settings.json").read_text())
        assert settings["outputStyle"] == "odd" and settings.get("hooks") and not settings.get("statusLine")
        assert Path(c["env"]["ODD_CLAUDE_HOME"], "current").exists(), "versioned install under the isolated ODD_CLAUDE_HOME"
        assert len([m for m in log_of(str(log) + ".mcp") if m["argv"][1] == "add"]) >= 1
        assert {p: p.exists() for p in real_home_before} == real_home_before
    finally:
        shutil.rmtree(os.path.dirname(c["env"]["CLAUDE_CONFIG_DIR"]), ignore_errors=True)


def test_settings_carries_only_the_sandbox_for_every_arm_records_say_whether_odd_claude_was_installed(tmp_path):
    _, _, log, opts = setup(tmp_path)
    out = run_eval(opts)
    for c in log_of(log):
        assert json.loads(c["argv"][c["argv"].index("--settings") + 1]) == SANDBOX
    for r in out["records"]:
        assert r["odd_installed"] == (r["arm"] != "none") and r["sandboxed"] is True and r["status"] == "ok", f"{r['run_id']}: {r['error']}"
        assert r["observed_plugins"] == [] and r["observed_output_style"] == ("default" if r["arm"] == "none" else "odd")
        assert r["observed_delegation"] == {"coord-on": "full", "coord-off": "organic"}.get(r["arm"])


def test_raw_stdout_of_each_run_is_saved_under_out_streams(tmp_path):
    _, _, _, opts = setup(tmp_path)
    for r in run_eval(opts)["records"]:
        f = Path(opts.out_dir, "streams", f"{r['run_id']}.jsonl")
        assert f.exists() and '"type": "result"' in f.read_text() and '"subtype": "init"' in f.read_text()


@pytest.mark.parametrize(("arm", "proof", "expect"), [
    ("coord-on", {"agents": []}, r"lack odd-worker"),
    ("coord-off", {"plugins": [{"name": "odd-claude", "source": "odd-claude@inline"}]}, r"legacy plugin odd-claude@inline"),
    ("coord-off", {"output_style": "default"}, r"output style.*default"),
    ("coord-on", {"delegation": "organic"}, r"delegation.*organic.*full"),
    ("coord-off", {"delegation": "full"}, r"delegation.*full.*organic"),
    ("coord-on", {"delegation": None}, r"delegation"),
    ("none", {"plugins": [{"name": "odd-claude", "source": "odd-claude@inline"}]}, r"odd-claude@inline"),
])
def test_invalid_runs_are_marked_invalid_still_graded_and_their_cost_recorded(tmp_path, arm, proof, expect):
    import re

    _, _, _, opts = setup(tmp_path, {"proof": proof})
    rec = run_one(plan_runs(opts.tasks, [arm], 1)[0], opts)
    assert rec["status"] == "invalid" and re.search(expect, rec["error"], re.I)
    assert rec["cost_usd"] == 0.5 and isinstance(rec["passed"], bool)


def test_the_report_excludes_invalid_runs_from_stats_and_lists_them_with_a_count_per_arm(tmp_path):
    _, _, _, opts = setup(tmp_path, {"proof": {"output_style": "default"}})
    opts.arms = ["none", "coord-on"]
    out = run_eval(opts)
    assert [r["status"] for r in out["records"]] == ["ok", "invalid"]
    import re

    md = render_report(out["records"], out)
    assert re.search(r"\| none \| 1 \| 0/1 \(0%\) \| 0\.500 .*\| 0 \| 0 \| n/a \|\n", md)
    assert re.search(r"\| coord-on \| 0 \| 0/0 \| n/a .*\| 1 \| 0 \| n/a \|\n", md)
    assert re.search(r"Invalid runs[\s\S]*- t1\.coord-on\.1: invalid", md) and re.search(r"Invalid runs[\s\S]*coord-on: 1", md)


# ---- budget guard ----

def test_the_budget_guard_stops_before_a_run_that_could_overrun_the_total_and_writes_runs_jsonl(tmp_path):
    root, _, log, opts = setup(tmp_path, {"stdout": good_stream(0.6)})
    opts.max_budget_usd, opts.total_budget_usd = 1, 2.5
    assert len(run_eval(opts)["records"]) == 3
    opts.total_budget_usd, opts.out_dir = 1.9, str(root / "out2")
    o2 = run_eval(opts)
    assert len(o2["records"]) == 2 and o2["stopped"]["skipped"] == 1 and len(log_of(log)) == 5
    assert len(Path(opts.out_dir, "runs.jsonl").read_text().strip().split("\n")) == 2


def test_a_run_with_unknown_cost_is_charged_its_cap(tmp_path):
    _, _, _, opts = setup(tmp_path, {"stdout": ""})
    opts.total_budget_usd, opts.max_budget_usd = 2, 1
    o = run_eval(opts)
    assert len(o["records"]) == 2 and o["stopped"]["skipped"] == 1


# ---- stats and report ----

def test_summarize():
    s = summarize([1, 2, 3, 4, None])
    assert (s["n"], s["mean"], s["median"]) == (4, 2.5, 2.5) and abs(s["stdev"] - 1.2909944) < 1e-6
    assert summarize([]) == {"n": 0, "mean": None, "median": None, "stdev": None} and summarize([5])["stdev"] is None and summarize([3, 1, 2])["median"] == 2


def test_report_aggregates_per_arm_and_per_task():
    import re

    def mk(arm, task, passed, cost, tokens, wall, sub):
        return {"arm": arm, "task": task, "passed": passed, "cost_usd": cost, "tokens": {"total": tokens}, "wall_ms": wall, "subagents": sub, "status": "ok", "error": None, "visible_tests_modified": False, "run_id": f"{task}.{arm}", "permission_denials": None}

    md = render_report([mk("none", "a", True, 1, 100, 10000, 0), mk("none", "a", False, 3, 300, 30000, 0), mk("coord-on", "a", True, 2, 200, 20000, 2)])
    assert re.search(r"\| none \| 2 \| 1/2 \(50%\) \| 2\.000 / 2\.000 / 1\.414 \| 200 / 200 / 141 \| 20\.0 / 20\.0 / 14\.1 \| 0\.00 / 0\.00 / 0\.00 \|", md)
    assert re.search(r"\| coord-on \| 1 \| 1/1 \(100%\) \| 2\.000 / 2\.000 / n/a", md)
    assert re.search(r"\| a \| 1/2 \| 2\.000 \| 1/1 \| 2\.000 \|", md) and "coord-off" not in md


def test_run_eval_output_feeds_the_report(tmp_path):
    _, _, _, opts = setup(tmp_path)
    o = run_eval(opts)
    md = render_report(o["records"], o)
    assert "Runs: 3 of 3 planned" in md and "| none | 1 | 0/1 (0%)" in md


# ---- named grade checks ----

def test_named_checks_all_must_pass_with_grade_and_are_recorded(tmp_path):
    _, _, _, opts = setup(tmp_path, task_over={"checks": {"a": "true", "b": "false"}, "difficulty": "hard"})
    rec = run_one(plan_runs(opts.tasks, ["none"], 1)[0], opts)
    assert rec["checks"] == {"a": True, "b": False} and rec["passed"] is False and rec["grade_exit_code"] != 0 and rec["difficulty"] == "hard"
    _, _, _, ok = setup(tmp_path / "ok", task_over={"checks": {"a": "true", "b": "true"}})
    ok.claude_bin = write_script(str(tmp_path / "ok" / "fix"), f'import os, sys\nos.makedirs("src", exist_ok=True)\nopen("src/value.txt", "w").write("fixed")\nsys.stdout.write({good_stream()!r})\n')
    rec2 = run_one(plan_runs(ok.tasks, ["none"], 1)[0], ok)
    assert rec2["checks"] == {"a": True, "b": True} and rec2["passed"] is True
    _, _, _, chk = setup(tmp_path / "grade", task_over={"checks": {"a": "true"}})
    assert run_one(plan_runs(chk.tasks, ["none"], 1)[0], chk)["passed"] is False, "checks pass but grade fails"


def test_a_task_without_checks_keeps_the_previous_record_shape(tmp_path):
    _, _, _, opts = setup(tmp_path)
    rec = run_one(plan_runs(opts.tasks, ["none"], 1)[0], opts)
    assert "checks" not in rec and "difficulty" not in rec


def test_the_loader_rejects_invalid_checks_difficulty_and_size_with_clear_errors(tmp_path):
    for over, msg in (({"checks": {}}, "checks must be"), ({"checks": {"a": ""}}, "checks must be"), ({"difficulty": ""}, "difficulty must be"), ({"size": "huge"}, "size must be")):
        d = tmp_path / msg.replace(" ", "_") / json.dumps(over).replace('"', "")[:8]
        make_task(str(d), "t", **over)
        with pytest.raises(ValueError, match=msg):
            load_tasks(str(d))
    make_task(str(tmp_path / "ok"), "big", size="large", difficulty="hard")
    assert load_tasks(str(tmp_path / "ok"))[0].size == "large"
    with pytest.raises(ValueError, match='unknown task "zz"; available: big'):
        load_tasks(str(tmp_path / "ok"), ["zz"])


def test_the_report_adds_pass_rates_per_check_name_only_when_some_run_has_checks():
    def rec(arm, checks):
        return {"arm": arm, "task": "t", "passed": all(checks.values()) if checks else True, "cost_usd": 1, "tokens": None, "wall_ms": 1, "subagents": 0, "status": "ok", "error": None, "visible_tests_modified": False, "run_id": "r", "permission_denials": None, **({"checks": checks} if checks else {})}

    md = render_report([rec("none", {"a": True, "b": False}), rec("none", {"a": True, "b": True})])
    assert "Check pass rates per arm" in md and "| none | 2/2 (100%) | 1/2 (50%) |" in md and "Check pass rates per task" in md
    assert "Check pass rates" not in render_report([rec("none", None)])


# ---- skills arm and --skills-installer ----

def test_skills_argv_loads_user_settings_with_the_sandbox_only():
    a = build_claude_argv(arm="skills", **BASE)
    assert "--plugin-dir" not in a and a[a.index("--setting-sources") + 1] == "user" and json.loads(a[a.index("--settings") + 1]) == SANDBOX


def test_the_skills_installer_runs_into_the_private_config_before_claude_and_never_installs_odd_claude(tmp_path):
    _, _, log, opts = setup(tmp_path, {"proof": {"agents": ["odd-worker"]}})
    inst = tmp_path / "install.sh"
    inst.write_text('#!/bin/sh\nmkdir -p "$2/agents" && echo x > "$2/agents/odd-worker.md" && echo "$@" > "$2/../skills-called"\n')
    opts.arms, opts.skills_installer = ["skills"], str(inst)
    rec = run_one(plan_runs(opts.tasks, ["skills"], 1)[0], opts)
    assert rec["status"] == "ok", rec["error"]
    assert rec["skills_installed"] is True and rec["odd_installed"] is False and rec["skills_installer"] == os.path.relpath(str(inst), os.getcwd())
    c = log_of(log)[0]
    assert c["installed"]["agents"] == ["odd-worker.md"] and c["delegation"] is None and c["env"]["ODD_CLAUDE_HOME"] is None


def test_a_skills_installer_failure_is_an_error_record_with_its_stderr_and_claude_is_never_spawned(tmp_path):
    _, _, log, opts = setup(tmp_path)
    inst = tmp_path / "install.sh"
    inst.write_text("#!/bin/sh\necho kaput >&2\nexit 4\n")
    opts.skills_installer = str(inst)
    rec = run_one(plan_runs(opts.tasks, ["skills"], 1)[0], opts)
    assert rec["status"] == "error" and "exit 4" in rec["error"] and "kaput" in rec["error"] and log_of(log) == []


def test_the_skills_arm_without_an_installer_is_an_error_record_and_the_proof_rules_hold(tmp_path):
    _, _, log, opts = setup(tmp_path)
    rec = run_one(plan_runs(opts.tasks, ["skills"], 1)[0], opts)
    assert rec["status"] == "error" and SKILLS_INSTALLER_REQUIRED in rec["error"] and log_of(log) == []
    proof_mismatches = eval_runner.proof_mismatches
    assert any("lack odd-worker" in m for m in proof_mismatches("skills", {"observed_agents": []}))
    assert proof_mismatches("skills", {"observed_agents": ["odd-worker"]}) == []
    assert any("lists the odd-worker agent" in m for m in proof_mismatches("none", {"observed_agents": ["odd-worker"]})) and proof_mismatches("none", {"observed_agents": []}) == []


# ---- cli ----

def test_parse_args_defaults_options_and_errors():
    a = parse_args([])
    assert (a.arms, a.trials, a.max_budget_usd, a.max_turns, a.total_budget_usd, a.model, a.claude_bin) == (["none", "coord-on", "coord-off"], 3, 2, 60, 70, "opus", "claude")
    assert a.tasks_dir == str(repo_root() / "bench" / "eval-tasks")
    b = parse_args(["--tasks", "a,b", "--arms", "none", "--trials", "2.7", "--model", "sonnet", "--keep-workspaces", "--skip-auth-check", "--dry-run"])
    assert (b.tasks, b.arms, b.trials, b.model, b.keep_workspaces, b.skip_auth_check, b.dry_run) == (["a", "b"], ["none"], 2, "sonnet", True, True, True)
    for argv, msg in ((["--trials", "0"], "--trials needs a positive number"), (["--arms", "x"], 'unknown arm "x"; available: none, coord-on, coord-off, skills'), (["--bogus"], 'unknown option "--bogus"'), (["--model"], "--model needs a value"), (["--arms", ","], "--arms needs at least one arm")):
        with pytest.raises(ValueError, match=msg.replace("(", r"\(")):
            parse_args(argv)


def test_skills_installer_flag_resolves_against_cwd_and_missing_path_directory_and_missing_arm_flag_are_clear_errors(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "i.sh").write_text("x")
    assert parse_args([]).skills_installer is None
    assert parse_args(["--skills-installer", "i.sh"]).skills_installer == str(tmp_path / "i.sh")
    with pytest.raises(ValueError, match="does not exist"):
        parse_args(["--skills-installer", "nope.sh"])
    with pytest.raises(ValueError, match="is not a file"):
        parse_args(["--skills-installer", str(tmp_path)])
    with pytest.raises(ValueError, match="needs a value"):
        parse_args(["--skills-installer"])
    with pytest.raises(ValueError) as e:
        parse_args(["--arms", "none,skills"])
    assert str(e.value) == SKILLS_INSTALLER_REQUIRED
    with pytest.raises(ValueError) as e2:
        main(["--arms", "skills", "--dry-run"], write=lambda s: None)
    assert str(e2.value) == SKILLS_INSTALLER_REQUIRED
    parse_args(["--arms", "none,coord-on"])


def test_dry_run_plans_6_tasks_x_3_arms_x_3_trials_54_runs_and_executes_nothing():
    out = []
    assert main(["--dry-run"], write=out.append) == 0
    text = "".join(out)
    assert "Plan: 6 tasks x 3 arms x 3 trials = 54 runs" in text and len([l for l in text.split("\n") if l.strip()[:1].isdigit() and ". " in l]) == 54
    assert "Skills installer:" not in text and "Dry run: nothing executed." in text


def test_dry_run_prints_the_installer_only_when_the_skills_arm_is_selected(tmp_path):
    inst = tmp_path / "install.sh"
    inst.write_text("x")
    out = []
    assert main(["--dry-run", "--arms", "none,skills", "--skills-installer", str(inst)], write=out.append) == 0
    text = "".join(out)
    assert f"Skills installer: {inst}" in text and "6 tasks x 2 arms x 3 trials = 36 runs" in text


def test_a_real_run_without_a_credential_in_the_environment_refuses_before_spawning_anything():
    with pytest.raises(ValueError, match="no credential in the environment"):
        main(["--arms", "none"], write=lambda s: None, env={"PATH": os.environ["PATH"]})


def test_a_full_cli_run_writes_runs_jsonl_and_report_md(tmp_path):
    root, tasks_dir, log, _ = setup(tmp_path)
    out_dir, out = tmp_path / "cli-out", []
    code = main(["--tasks-dir", str(tasks_dir), "--arms", "none,coord-on", "--trials", "1", "--out", str(out_dir), "--claude-bin", str(root / "fake-claude"), "--max-budget-usd", "1"], write=out.append, env={"PATH": os.environ["PATH"], "ANTHROPIC_API_KEY": "k"}, install=make_fake_install(str(root)))
    assert code == 0
    assert len(Path(out_dir, "runs.jsonl").read_text().strip().split("\n")) == 2
    assert "# Eval report" in Path(out_dir, "report.md").read_text()
    assert "t1.none.1: ok" in "".join(out) and "2/2 runs" in "".join(out)


def test_the_eval_entry_point_reports_usage_errors_as_exit_2_and_help_as_exit_0():
    r = subprocess.run([sys.executable, "-m", "bench", "eval", "--trials", "0"], cwd=repo_root(), capture_output=True, text=True, timeout=60)
    assert r.returncode == 2 and "eval: --trials needs a positive number" in r.stderr
    assert subprocess.run([sys.executable, "-m", "bench", "eval", "--help"], cwd=repo_root(), capture_output=True, text=True, timeout=60).returncode == 0


def test_install_odd_passes_the_parents_uv_cache_dir_and_offline_switch_through(tmp_path, monkeypatch):
    seen = {}

    def fake_run(argv, **kw):
        seen.setdefault("env", kw.get("env"))
        return subprocess.CompletedProcess(argv, 0, "{}", "")

    monkeypatch.setenv("UV_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("UV_OFFLINE", "1")
    monkeypatch.setattr("bench.odd_bench.eval.install.subprocess.run", fake_run)
    dirs = run_dirs(str(tmp_path / "r"))
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "pyproject.toml").write_text("")
    install_odd(InstallContext(str(tmp_path / "src"), dirs, {"PATH": os.environ["PATH"]}, "/bin/true"))
    assert seen["env"]["UV_CACHE_DIR"] == str(tmp_path / "cache") and seen["env"]["UV_OFFLINE"] == "1"


def test_every_error_of_the_eval_entry_point_is_exit_2_including_an_unwritable_out(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    r = subprocess.run([sys.executable, "-m", "bench", "eval", "--arms", "none", "--skip-auth-check", "--trials", "1", "--out", str(blocker / "sub")], cwd=repo_root(), capture_output=True, text=True, timeout=60)
    assert r.returncode == 2 and r.stderr.startswith("eval: ")
