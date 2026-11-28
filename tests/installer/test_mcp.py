"""Port of v9 installer/mcp.spec.ts. The runner is injected: the real `claude mcp` never runs. The odd-review argv is the intended v10 difference."""
import json
import os

import pytest

from odd_claude.installer.mcp import RunResult, apply_mcp, plan_mcp, remove_mcp

ENV = {"CLAUDE_CONFIG_DIR": "/tmp/cfg"}
REVIEW_ARGV = ["mcp", "add", "-s", "user", "odd-review", "--", "/o/current/venv/bin/python", "-m", "odd_claude.mcp.review_server"]
CODEGRAPH_ARGV = ["mcp", "add", "-s", "user", "codegraph", "--", "codegraph", "serve", "--mcp"]


def fake(existing, list_fails=False, get_fails=False, add_fails=None):
    calls = []
    reg = list(existing)

    def runner(cmd, args, env=None):
        calls.append({"cmd": cmd, "args": args, "env": env})
        if cmd != "claude" or args[0] != "mcp":
            return RunResult(2, "", "unexpected")
        b = args[1]
        if b == "get":
            if get_fails:
                return RunResult(1, "", "boom")
            return RunResult(0, f"{args[2]}:\n  Scope: User", "") if args[2] in reg else RunResult(1, "", f"No MCP server found with name: {args[2]}")
        if b == "list":
            if list_fails:
                return RunResult(1, "", "boom")
            return RunResult(0, "Checking MCP server health...\n\n" + "\n".join(f"{n}: cmd - ✓ Connected" for n in reg) + "\n", "")
        if b == "add":
            if add_fails == args[4]:
                return RunResult(1, "", "add failed")
            reg.append(args[4])
            return RunResult(0, "", "")
        if b == "remove":
            if args[4] in reg:
                reg.remove(args[4])
            return RunResult(0, "", "")
        return RunResult(2, "", "unexpected")

    return runner, calls, reg


def mut(calls):
    return [c["args"] for c in calls if c["args"][1] in ("add", "remove")]


@pytest.fixture
def state(tmp_path):
    return str(tmp_path / "state" / "settings-state.json")


def added_of(p):
    with open(p) as f:
        return json.load(f)["mcp"]["added"]


def state_with(p, added):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        json.dump({"version": 1, "mcp": {"added": added}}, f)


def test_apply_registers_odd_review_and_codegraph_with_exact_argv_passing_env_through(state):
    runner, calls, _ = fake([])
    r = apply_mcp(runner, "/o/current", state, env=ENV)
    assert mut(calls) == [REVIEW_ARGV, CODEGRAPH_ARGV]
    assert [x["status"] for x in r["results"]] == ["added", "added"]
    assert all(c["env"] is ENV and c["cmd"] == "claude" for c in calls)
    assert added_of(state) == ["odd-review", "codegraph"]


def test_existing_servers_are_skipped_and_never_recorded_as_ours(state):
    runner, calls, _ = fake(["codegraph"])
    plan = plan_mcp(runner, "/o/current", env=ENV)
    assert [[x["name"], x["action"]] for x in plan["servers"]] == [["odd-review", "add"], ["codegraph", "skip-existing"]]
    assert mut(calls) == []
    apply_mcp(runner, "/o/current", state, env=ENV)
    assert added_of(state) == ["odd-review"]


def test_a_failing_add_is_reported_and_the_others_continue(state):
    runner, _, _ = fake([], add_fails="codegraph")
    r = apply_mcp(runner, "/o/current", state, env=ENV)
    assert [x["status"] for x in r["results"]] == ["added", "failed"]
    assert "add failed" in r["results"][1]["detail"]
    assert added_of(state) == ["odd-review"]


def test_when_detection_fails_the_server_is_unknown_and_nothing_is_added(state):
    runner, calls, _ = fake([], get_fails=True, list_fails=True)
    r = apply_mcp(runner, "/o/current", state, env=ENV)
    assert [x["status"] for x in r["results"]] == ["unknown", "unknown"]
    assert r["results"][0]["detail"] == "could not detect existing servers: boom"
    assert mut(calls) == []
    assert not os.path.exists(state)


def test_detection_falls_back_to_mcp_list_when_get_fails_ambiguously():
    runner, calls, _ = fake(["odd-review"], get_fails=True)
    plan = plan_mcp(runner, "/o/current", env=ENV)
    assert [x["action"] for x in plan["servers"]] == ["skip-existing", "add"]
    assert any(c["args"][1] == "list" for c in calls)


def test_remove_mcp_removes_only_the_servers_we_recorded_then_forgets_them(state):
    runner, calls, reg = fake(["codegraph"])
    apply_mcp(runner, "/o/current", state, env=ENV)
    calls.clear()
    r = remove_mcp(runner, state, env=ENV)
    assert mut(calls) == [["mcp", "remove", "-s", "user", "odd-review"]]
    assert [x["status"] for x in r["results"]] == ["removed"]
    assert reg == ["codegraph"]
    assert remove_mcp(runner, state, env=ENV)["results"] == []


REAL_MISSING = 'No MCP server named "odd-review". Configured servers: codegraph, engram, plugin:odd-claude:review'
REAL_GET_OK = "codegraph:\n  Scope: User config (available in all your projects)\n  Status: ✔ Connected\n  Type: stdio\n  Command: codegraph\n  Args: serve --mcp\n"
REAL_LIST = "Checking MCP server health…\n\nplugin:playwright:playwright: npx @playwright/mcp - ✔ Connected\nplugin:odd-claude:review: node x.js - ✔ Connected\ncodegraph: codegraph serve --mcp - ✔ Connected\n"


def test_real_cli_output_get_exit_1_with_no_mcp_server_named_is_absent_exit_0_is_present():
    def runner(c, args, env=None):
        if args[1] == "get" and args[2] == "codegraph":
            return RunResult(0, REAL_GET_OK, "")
        return RunResult(1, "", REAL_MISSING) if args[1] == "get" else RunResult(9, "", "list must not be needed")

    assert [x["action"] for x in plan_mcp(runner, "/o/current", env=ENV)["servers"]] == ["add", "skip-existing"]


def test_real_cli_output_list_fallback_matches_the_exact_name_followed_by_colon_space():
    runner = lambda c, args, env=None: RunResult(1, "", "boom") if args[1] == "get" else RunResult(0, REAL_LIST, "")
    # "plugin:odd-claude:review" must not count as "odd-review"; codegraph is listed.
    assert [x["action"] for x in plan_mcp(runner, "/o/current", env=ENV)["servers"]] == ["add", "skip-existing"]


def test_plan_registers_odd_review_and_codegraph_no_odd_peers_with_python_module_argv():
    runner, _, _ = fake([])
    plan = plan_mcp(runner, "/o/current/", env=ENV)
    assert [x["name"] for x in plan["servers"]] == ["odd-review", "codegraph"]
    argv = {x["name"]: x["argv"] for x in plan["servers"]}
    assert argv["odd-review"] == REVIEW_ARGV
    assert argv["codegraph"] == CODEGRAPH_ARGV
    assert "node" not in argv["odd-review"]
    import importlib.util

    assert importlib.util.find_spec("odd_claude.mcp.review_server") is not None, "the registered module exists"


def test_apply_retires_an_odd_peers_we_added(state):
    runner, calls, reg = fake(["odd-peers", "codegraph"])
    state_with(state, ["odd-peers", "codegraph"])
    r = apply_mcp(runner, "/o/current", state, env=ENV)
    assert mut(calls) == [["mcp", "remove", "-s", "user", "odd-peers"], REVIEW_ARGV]
    assert next(x for x in r["results"] if x["name"] == "odd-peers") == {"name": "odd-peers", "status": "removed", "detail": "retired: native cross-session messaging"}
    assert added_of(state) == ["codegraph", "odd-review"]
    assert sorted(reg) == ["codegraph", "odd-review"]


def test_apply_never_touches_an_odd_peers_that_is_not_recorded_as_ours(state):
    runner, calls, reg = fake(["odd-peers"])
    state_with(state, ["codegraph"])
    r = apply_mcp(runner, "/o/current", state, env=ENV)
    assert not any(a[1] == "remove" for a in mut(calls))
    assert not any(x["name"] == "odd-peers" for x in r["results"])
    assert "odd-peers" in reg


def test_a_failed_odd_peers_removal_is_reported_stays_recorded_and_does_not_abort(state):
    base, _, _ = fake(["odd-peers"])
    runner = lambda c, a, env=None: RunResult(1, "", "remove failed") if a[1] == "remove" else base(c, a, env)
    state_with(state, ["odd-peers"])
    r = apply_mcp(runner, "/o/current", state, env=ENV)
    assert next(x for x in r["results"] if x["name"] == "odd-peers") == {"name": "odd-peers", "status": "failed", "detail": "remove failed"}
    assert any(x["name"] == "odd-review" and x["status"] == "added" for x in r["results"])
    assert added_of(state) == ["odd-peers", "odd-review", "codegraph"]


def test_remove_mcp_still_removes_an_odd_peers_recorded_by_an_old_state_file(state):
    runner, calls, _ = fake(["odd-review", "odd-peers", "codegraph"])
    state_with(state, ["odd-review", "odd-peers", "codegraph"])
    r = remove_mcp(runner, state, env=ENV)
    assert [a[4] for a in mut(calls)] == ["odd-review", "odd-peers", "codegraph"]
    assert [x["status"] for x in r["results"]] == ["removed"] * 3
    assert added_of(state) == []


def test_apply_removes_the_legacy_peers_directory_a_missing_directory_is_fine(state, tmp_path):
    runner, _, _ = fake(["odd-review", "codegraph"])
    data = tmp_path / "data"
    (data / "peers" / "mailbox").mkdir(parents=True)
    (data / "peers" / "grants.json").write_text("{}")
    (data / "keep.json").write_text("{}")
    apply_mcp(runner, "/o/current", state, env=ENV, data_dir=str(data))
    assert not (data / "peers").exists()
    assert (data / "keep.json").exists()
    apply_mcp(runner, "/o/current", state, env=ENV, data_dir=str(data))
    apply_mcp(runner, "/o/current", state, env=ENV, data_dir=str(data / "absent"))


def test_a_recorded_odd_peers_the_user_already_removed_is_dropped_without_a_remove_call(state):
    runner, calls, _ = fake(["odd-review", "codegraph"])
    state_with(state, ["odd-peers"])
    r = apply_mcp(runner, "/o/current", state, env=ENV)
    assert not any(a[1] == "remove" for a in mut(calls))
    peers = next(x for x in r["results"] if x["name"] == "odd-peers")
    assert peers["status"] == "removed" and "already absent" in peers["detail"]
    assert added_of(state) == []


def test_a_remove_failure_saying_not_found_counts_as_already_removed(state):
    base, _, _ = fake([], get_fails=True)

    def runner(c, a, env=None):
        if a[1] == "list":
            return RunResult(0, "odd-peers: x - ok\n", "")
        if a[1] == "remove":
            return RunResult(1, "", "No MCP server found with name: odd-peers")
        return base(c, a, env)

    state_with(state, ["odd-peers"])
    r = apply_mcp(runner, "/o/current", state, env=ENV)
    assert next(x for x in r["results"] if x["name"] == "odd-peers")["status"] == "removed"
    assert "odd-peers" not in added_of(state)


def test_a_peers_symlink_is_unlinked_and_its_target_is_left_alone(state, tmp_path):
    runner, _, _ = fake(["odd-review", "codegraph"])
    data, target = tmp_path / "data", tmp_path / "target"
    data.mkdir()
    target.mkdir()
    (target / "keep.txt").write_text("k")
    os.symlink(target, data / "peers")
    apply_mcp(runner, "/o/current", state, env=ENV, data_dir=str(data))
    assert not os.path.lexists(data / "peers")
    assert (target / "keep.txt").exists()


@pytest.mark.skipif(os.getuid() == 0, reason="root ignores directory modes")
def test_an_unremovable_peers_directory_becomes_a_warning_entry_and_the_other_servers_still_register(state, tmp_path):
    runner, calls, _ = fake([])
    data = tmp_path / "data"
    sess = data / "peers" / "sess"
    sess.mkdir(parents=True)
    (sess / "f").write_text("x")
    os.chmod(sess, 0o500)
    try:
        r = apply_mcp(runner, "/o/current", state, env=ENV, data_dir=str(data))
        peers = next(x for x in r["results"] if x["name"] == "peers-dir")
        assert peers["status"] == "failed" and peers["detail"].startswith("could not remove legacy peers directory: ")
        assert [a[4] for a in mut(calls)] == ["odd-review", "codegraph"]
    finally:
        os.chmod(sess, 0o700)


def test_runner_exceptions_become_failed_results(state):
    def runner(c, a, env=None):
        raise OSError("spawn claude ENOENT")

    plan = plan_mcp(runner, "/o/current", env=ENV)
    assert [x["action"] for x in plan["servers"]] == ["unknown", "unknown"]
    assert plan["servers"][0]["detail"] == "could not detect existing servers: spawn claude ENOENT"


def test_foreign_state_keys_survive_apply_and_remove(state):
    runner, _, _ = fake([])
    os.makedirs(os.path.dirname(state))
    with open(state, "w") as f:
        json.dump({"version": 1, "update": {"checkedAt": "x"}, "settings": {}}, f)
    apply_mcp(runner, "/o/current", state, env=ENV)
    remove_mcp(runner, state, env=ENV)
    with open(state) as f:
        st = json.load(f)
    assert st["update"] == {"checkedAt": "x"} and st["settings"] == {} and st["mcp"] == {"added": []}


V9_REVIEW_ARGV = ["mcp", "add", "-s", "user", "odd-review", "--", "node", "/o/current/dist/mcp/review-server.js"]


def test_apply_mcp_rewrites_our_recorded_v9_registration(tmp_path):
    st = tmp_path / "state.json"
    st.write_text('{"mcp":{"added":["odd-review"]},"version":1}\n')
    calls, ex = [], {"odd-review"}

    def r(cmd, args, env=None):
        calls.append(args)
        if args[:2] == ["mcp", "get"]:
            return RunResult(0, "ok", "") if args[2] in ex else RunResult(1, "", f"No MCP server found with name: {args[2]}")
        if args[1] == "remove":
            ex.discard(args[4])
        if args[1] == "add":
            ex.add(args[4])
        return RunResult(0, "", "")

    res = apply_mcp(r, "/h/.odd-claude/current", str(st))
    assert ["mcp", "remove", "-s", "user", "odd-review"] in calls
    assert ["mcp", "add", "-s", "user", "odd-review", "--", "/h/.odd-claude/current/venv/bin/python", "-m", "odd_claude.mcp.review_server"] in calls
    assert calls.index(["mcp", "remove", "-s", "user", "odd-review"]) < calls.index(next(a for a in calls if a[1] == "add" and a[4] == "odd-review"))
    assert next(x for x in res["results"] if x["name"] == "odd-review")["status"] == "added"
    assert added_of(str(st)) == ["odd-review", "codegraph"]


def test_a_registered_server_we_did_not_record_is_never_rewritten(state):
    runner, calls, reg = fake(["odd-review"])
    state_with(state, ["codegraph"])
    r = apply_mcp(runner, "/o/current", state, env=ENV)
    assert not any(a[1] == "remove" for a in mut(calls))
    assert next(x for x in r["results"] if x["name"] == "odd-review")["status"] == "skipped"


def test_a_failed_rewrite_removal_leaves_the_server_recorded_and_untouched(state):
    base, calls, reg = fake(["odd-review", "codegraph"])
    runner = lambda c, a, env=None: RunResult(1, "", "remove failed") if a[1] == "remove" else base(c, a, env)
    state_with(state, ["odd-review"])
    r = apply_mcp(runner, "/o/current", state, env=ENV)
    assert next(x for x in r["results"] if x["name"] == "odd-review") == {"name": "odd-review", "status": "failed", "detail": "remove failed"}
    assert not any(a[1] == "add" for a in mut(calls))
    assert added_of(state) == ["odd-review"]


def test_shape_v9_registers_odd_review_with_the_node_argv_and_rewrites_a_recorded_v10_one(state):
    runner, calls, reg = fake(["odd-review"])
    state_with(state, ["odd-review"])
    apply_mcp(runner, "/o/current/", state, env=ENV, shape="v9")
    assert ["mcp", "remove", "-s", "user", "odd-review"] in mut(calls)
    assert V9_REVIEW_ARGV in mut(calls)
    assert plan_mcp(fake([])[0], "/o/current", shape="v9")["servers"][0]["argv"] == V9_REVIEW_ARGV
    assert plan_mcp(fake([])[0], "/o/current")["servers"][0]["argv"] == REVIEW_ARGV
