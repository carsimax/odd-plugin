"""Port of plugin-migration.spec.ts: detection, uninstall, marketplace states, data-dir candidates and state copying."""
import json
import os

import pytest

from odd_claude.installer.mcp import RunResult
from odd_claude.installer.plugin_migration import detect_odd_plugin, migrate_from_plugin, migrate_plugin_state, plugin_data_dir

ENV = {"CLAUDE_CONFIG_DIR": "/tmp/cfg"}


def fake(replies: dict):
    calls: list[list[str]] = []

    def runner(cmd, args, env=None):
        assert cmd == "claude"
        calls.append(list(args))
        r = replies.get(" ".join(args), {"code": 1, "stderr": "unknown command"})
        return RunResult(r["code"], r.get("stdout", ""), r.get("stderr", ""))

    return runner, calls


def test_detect_lists_plugins_with_json_and_keeps_ids_starting_with_odd_claude_at():
    runner, calls = fake({"plugin list --json": {"code": 0, "stdout": json.dumps([{"id": "odd-claude@odd-plugin", "scope": "user"}, {"id": "other@x"}, {"id": "odd-claude@local"}, {"id": "x-odd-claude@y"}])}})
    assert detect_odd_plugin(runner, ENV) == {"ok": True, "ids": ["odd-claude@odd-plugin", "odd-claude@local"]}
    assert calls == [["plugin", "list", "--json"]]


def test_detect_reports_failures_and_garbage_instead_of_raising():
    assert detect_odd_plugin(fake({"plugin list --json": {"code": 1, "stderr": "nope"}})[0], ENV) == {"ok": False, "error": "claude plugin list --json failed: nope"}
    assert detect_odd_plugin(fake({"plugin list --json": {"code": 0, "stdout": "not json"}})[0], ENV) == {"ok": False, "error": "claude plugin list --json returned output that is not a JSON list"}

    def boom(cmd, args, env=None):
        raise OSError("spawn claude ENOENT")

    assert detect_odd_plugin(boom, ENV) == {"ok": False, "error": "claude plugin list --json failed: spawn claude ENOENT"}


def test_migrate_uninstalls_each_id_then_removes_the_odd_claude_marketplace_when_listed():
    runner, calls = fake({
        "plugin uninstall odd-claude@odd-plugin": {"code": 0},
        "plugin marketplace list --json": {"code": 0, "stdout": json.dumps([{"name": "odd-claude"}, {"name": "other"}])},
        "plugin marketplace remove odd-claude": {"code": 0},
    })
    assert migrate_from_plugin(runner, ["odd-claude@odd-plugin"], ENV) == {"uninstalled": ["odd-claude@odd-plugin"], "failed": [], "marketplace": "removed"}
    assert calls == [["plugin", "uninstall", "odd-claude@odd-plugin"], ["plugin", "marketplace", "list", "--json"], ["plugin", "marketplace", "remove", "odd-claude"]]


def test_migrate_reports_a_failed_uninstall_skips_the_marketplace_and_never_raises():
    runner, calls = fake({"plugin uninstall a@b": {"code": 1, "stderr": "denied"}, "plugin uninstall odd-claude@c": {"code": 0}})
    r = migrate_from_plugin(runner, ["a@b", "odd-claude@c"], ENV)
    assert (r["uninstalled"], r["failed"], r["marketplace"]) == (["odd-claude@c"], [{"id": "a@b", "error": "denied"}], "skipped")
    assert not any(c[1] == "marketplace" for c in calls)

    def boom(cmd, args, env=None):
        raise RuntimeError("boom")

    assert migrate_from_plugin(boom, ["x@y"], ENV)["failed"][0]["error"] == "boom"


def test_marketplace_states_absent_and_unsupported_when_the_list_command_fails():
    assert migrate_from_plugin(fake({"plugin marketplace list --json": {"code": 0, "stdout": "[]"}})[0], [], ENV)["marketplace"] == "absent"
    r = migrate_from_plugin(fake({})[0], [], ENV)
    assert (r["marketplace"], r["marketplaceError"]) == ("unsupported", "unknown command")


def test_plugin_data_dir_lists_odd_claude_candidates_only(tmp_path):
    assert plugin_data_dir(str(tmp_path)) == []
    base = tmp_path / "plugins" / "data"
    for n in ("odd-claude-odd-plugin", "odd-claude-local", "other-plugin"):
        (base / n).mkdir(parents=True)
    (base / "odd-claude-file").write_text("not a dir")
    assert plugin_data_dir(str(tmp_path)) == [str(base / "odd-claude-local"), str(base / "odd-claude-odd-plugin")]


def test_migrate_plugin_state_copies_only_the_known_files_and_never_overwrites(tmp_path):
    src, dst = tmp_path / "from", tmp_path / "to"
    src.mkdir()
    dst.mkdir()
    for n, c in (("profiles.json", "OLD-PROFILES"), ("persona.json", "OLD-PERSONA"), ("delegation.json", "OLD-DELEG"), ("random.json", "NOPE")):
        (src / n).write_text(c)
    (dst / "persona.json").write_text("NEW-PERSONA")
    r = migrate_plugin_state(str(src), str(dst))
    assert (sorted(r["copied"]), r["skipped"]) == (["delegation.json", "profiles.json"], ["persona.json"])
    assert (dst / "persona.json").read_text() == "NEW-PERSONA" and (dst / "profiles.json").read_text() == "OLD-PROFILES"
    assert sorted(os.listdir(dst)) == ["delegation.json", "persona.json", "profiles.json"]
    assert migrate_plugin_state(str(tmp_path / "missing"), str(dst)) == {"copied": [], "skipped": []}
