"""Port of v9 installer/builtin-plugins.spec.ts (runner injected; never the real `claude`)."""
import json

from odd_claude.installer.builtin_plugins import builtin_plugin_changes, discover_builtin_plugins
from odd_claude.installer.mcp import RunResult

REAL = json.dumps([
    {"id": "cc-plugin-agents-md@builtin", "version": "unknown", "scope": "user", "enabled": False, "hasUserConfig": True},
    {"id": "cc-plugin-sec-default@builtin", "scope": "managed", "enabled": True},
    {"id": "cc-plugin-privacy@builtin", "scope": "user", "enabled": True},
    {"id": "corp-guard@builtin", "scope": "managed", "enabled": True},
    {"id": "other@marketplace", "scope": "user", "enabled": True},
    {"id": "plain", "scope": "user"},
])


def ok(stdout):
    return lambda cmd, args, env=None: RunResult(0, stdout, "")


def found():
    r = discover_builtin_plugins(ok(REAL))
    assert r["ok"]
    return r["plugins"]


def test_discovery_runs_plugin_list_json_and_keeps_only_builtin_entries():
    seen = {}

    def runner(cmd, args, env=None):
        seen.update(cmd=cmd, args=args)
        return RunResult(0, REAL, "")

    r = discover_builtin_plugins(runner)
    assert seen == {"cmd": "claude", "args": ["plugin", "list", "--json"]}
    assert r["ok"]
    assert [[p["id"], p["protected"]] for p in r["plugins"]] == [
        ["cc-plugin-agents-md@builtin", False], ["cc-plugin-sec-default@builtin", True], ["cc-plugin-privacy@builtin", False], ["corp-guard@builtin", True],
    ]


def test_discovery_passes_the_env_to_the_runner():
    got = []
    discover_builtin_plugins(lambda c, a, env=None: got.append(env) or RunResult(0, "[]", ""), {"X": "1"})
    assert got == [{"X": "1"}]


def raises(cmd, args, env=None):
    raise OSError("spawn claude ENOENT")


def test_discovery_failures_return_ok_false_with_an_error():
    runners = [lambda c, a, env=None: RunResult(1, "", "boom\nmore"), lambda c, a, env=None: RunResult(None, "", ""), ok("not json"), ok('{"a":1}'), raises]
    for runner in runners:
        r = discover_builtin_plugins(runner)
        assert r["ok"] is False and r["error"]
    assert discover_builtin_plugins(lambda c, a, env=None: RunResult(1, "", "boom\nmore")) == {"ok": False, "error": "claude plugin list failed: boom"}
    assert discover_builtin_plugins(ok("not json"))["error"] == "claude plugin list --json did not return valid JSON"
    assert discover_builtin_plugins(ok('{"a":1}'))["error"] == "claude plugin list --json did not return a list"
    assert discover_builtin_plugins(raises)["error"] == "claude plugin list failed: spawn claude ENOENT"


def test_mode_all_disables_every_non_protected_builtin():
    r = builtin_plugin_changes(found(), {"mode": "all"})
    assert r.changes == [{"path": ["enabledPlugins", "cc-plugin-agents-md@builtin"], "value": False}, {"path": ["enabledPlugins", "cc-plugin-privacy@builtin"], "value": False}]
    assert r.unknown == [] and r.protected_skipped == []


def test_mode_keep_changes_nothing():
    r = builtin_plugin_changes(found(), {"mode": "keep"})
    assert (r.changes, r.unknown, r.protected_skipped) == ([], [], [])


def test_subset_disables_only_chosen_ids_reports_unknown_and_protected():
    r = builtin_plugin_changes(found(), {"mode": "subset", "ids": ["cc-plugin-privacy@builtin", "nope@builtin", "cc-plugin-sec-default@builtin", "other@marketplace", "nope@builtin"]})
    assert r.changes == [{"path": ["enabledPlugins", "cc-plugin-privacy@builtin"], "value": False}]
    assert r.unknown == ["nope@builtin", "other@marketplace"]
    assert r.protected_skipped == ["cc-plugin-sec-default@builtin"]
