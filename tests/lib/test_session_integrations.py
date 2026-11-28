"""Port of v9 lib/session-integrations.spec.ts (10 library cases; the SessionStart hook case is T3) plus real_integration_deps cases."""
import os

import pytest

from odd_claude.lib.lock import lock_path
from odd_claude.lib.session_integrations import (
    WARMUP_STALE_MS, IntegrationDeps, LaunchCtx, launch_locked, real_integration_deps, real_spawn_child, run_session_integrations,
)
from odd_claude.lib.skill_registry import refresh_registry, RefreshDeps
from odd_claude.lib.state import StateOptions


@pytest.fixture
def s(tmp_path):
    base = str(tmp_path)
    cwd, home = os.path.join(base, "proj"), os.path.join(base, "home")
    os.makedirs(os.path.join(cwd, "skills", "one"))
    os.makedirs(home)
    open(os.path.join(cwd, "skills", "one", "SKILL.md"), "w").write("---\nname: one\ndescription: Trigger: one\n---\n")
    return type("S", (), {"base": base, "cwd": cwd, "home": home})


def deps(home, **over):
    launched, refreshed, logs = [], [], []
    d = IntegrationDeps(home=home, env={}, has_index=lambda c: False, is_broad_dir=lambda c: False, is_trusted=lambda c: True,
                        launch_warmup=launched.append, launch_registry_refresh=refreshed.append, log=logs.append)
    for k, v in over.items():
        setattr(d, k, v)
    d.launched, d.refreshed, d.logs = launched, refreshed, logs
    return d


def write_registry(s):
    refresh_registry(RefreshDeps(cwd=s.cwd, home=s.home, plugins=[], env={}, git_tracked=lambda c, t: []))


def test_registry_existing_yields_one_short_line_and_background_refresh_nothing_written_inline(s):
    write_registry(s)
    reg = os.path.join(s.cwd, ".atl", "skill-registry.md")
    before = open(reg).read()
    d = deps(s.home)
    lines = run_session_integrations(s.cwd, d)["extraLines"]
    assert lines == [f"Skill registry: {reg} (1 skill) indexes project, user and plugin skills by trigger and path; read it when delegating and pass exact SKILL.md paths to subagents."]
    assert len(lines[0]) < 400
    assert d.refreshed == [s.cwd]
    assert open(reg).read() == before


def test_registry_plural_noun(s):
    os.makedirs(os.path.join(s.cwd, "skills", "two"))
    open(os.path.join(s.cwd, "skills", "two", "SKILL.md"), "w").write("---\nname: two\n---\n")
    write_registry(s)
    assert "(2 skills)" in run_session_integrations(s.cwd, deps(s.home))["extraLines"][0]


def test_registry_first_start_no_line_no_inline_write_refresh_launched(s):
    d = deps(s.home)
    assert run_session_integrations(s.cwd, d) == {"extraLines": []}
    assert not os.path.exists(os.path.join(s.cwd, ".atl"))
    assert d.refreshed == [s.cwd] and d.launched == []


def test_registry_opt_out_and_broad_dir_leave_project_untouched(s):
    write_registry(s)
    d = deps(s.home, env={"ODD_CLAUDE_NO_SKILL_REGISTRY": "1"})
    assert run_session_integrations(s.cwd, d)["extraLines"] == [] and d.refreshed == []
    b = deps(s.home, is_broad_dir=lambda c: True)
    assert run_session_integrations(s.cwd, b)["extraLines"] == [] and b.refreshed == []


def test_warmup_indexed_but_untrusted_never_launches(s):
    d = deps(s.home, has_index=lambda c: True, is_trusted=lambda c: False)
    run_session_integrations(s.cwd, d)
    assert d.launched == []


def test_warmup_indexed_and_trusted_launches_once(s):
    d = deps(s.home, has_index=lambda c: True)
    run_session_integrations(s.cwd, d)
    assert d.launched == [s.cwd]


def test_failures_are_logged_never_raised(s):
    def refresh(c):
        raise RuntimeError("refresh spawn failed")

    def warm(c):
        raise RuntimeError("spawn failed")

    d = deps(s.home, has_index=lambda c: True, launch_registry_refresh=refresh, launch_warmup=warm)
    assert run_session_integrations(s.cwd, d)["extraLines"] == []
    logs = "\n".join(d.logs)
    assert "skill registry refresh launch failed: refresh spawn failed" in logs and "codegraph warm-up launch failed: spawn failed" in logs


def ctx(data, spawned, **over):
    return LaunchCtx(data_dir=data, env={}, spawn_child=lambda args, env: spawned.append(args) or 4242, is_alive=lambda p: True, **over)


def test_lock_second_launch_does_not_spawn_keyed_per_project(s):
    data, spawned = os.path.join(s.base, "data"), []
    assert launch_locked("warm", s.cwd, ctx(data, spawned)) == "launched"
    assert launch_locked("warm", s.cwd, ctx(data, spawned)) == "locked"
    assert len(spawned) == 1
    assert launch_locked("warm", os.path.join(s.base, "other"), ctx(data, spawned)) == "launched"
    assert launch_locked("registry", s.cwd, ctx(data, spawned)) == "launched"
    assert spawned == [["codegraph-warm.js", s.cwd], ["codegraph-warm.js", os.path.join(s.base, "other")], ["skill-registry.js", "--cwd", s.cwd]]


def test_lock_stale_dead_pid_or_old_is_replaced(s):
    data, spawned = os.path.join(s.base, "data"), []
    assert launch_locked("warm", s.cwd, ctx(data, spawned, now=lambda: 1_000)) == "launched"
    assert launch_locked("warm", s.cwd, LaunchCtx(data, {}, lambda a, e: spawned.append(a) or 4242, now=lambda: 2_000, is_alive=lambda p: False)) == "launched"
    assert launch_locked("warm", s.cwd, ctx(data, spawned, now=lambda: 2_500)) == "locked"
    assert launch_locked("warm", s.cwd, ctx(data, spawned, now=lambda: 2_000 + WARMUP_STALE_MS + 1)) == "launched"
    assert len(spawned) == 3


def test_lock_spawn_failure_releases_no_data_dir_no_spawn_none_pid(s):
    data = os.path.join(s.base, "data")

    def nope(args, env):
        raise RuntimeError("nope")

    with pytest.raises(RuntimeError, match="nope"):
        launch_locked("warm", s.cwd, LaunchCtx(data, {}, nope, is_alive=lambda p: True))
    assert not os.path.exists(lock_path(data, "warm", s.cwd))
    spawned = []
    assert launch_locked("warm", s.cwd, ctx(None, spawned)) == "no-data-dir" and spawned == []
    assert launch_locked("warm", s.cwd, ctx("", spawned)) == "no-data-dir"
    with pytest.raises(RuntimeError, match="no child pid"):
        launch_locked("warm", s.cwd, LaunchCtx(data, {}, lambda a, e: None, is_alive=lambda p: True))
    assert not os.path.exists(lock_path(data, "warm", s.cwd))


def test_child_gets_resolved_data_dir_over_inherited_env(s):
    data, seen = os.path.join(s.base, "data"), []
    c = LaunchCtx(data, {"ODD_CLAUDE_DATA": "/other", "CLAUDE_PLUGIN_DATA": "/plug", "KEEP": "1"}, lambda a, e: seen.append(e) or 4242, is_alive=lambda p: True)
    assert launch_locked("registry", s.cwd, c) == "launched"
    assert seen[0]["ODD_CLAUDE_DATA"] == data and seen[0]["KEEP"] == "1" and seen[0]["CLAUDE_PLUGIN_DATA"] == "/plug"


def test_real_integration_deps_wiring_and_no_data_dir_log(s):
    logs = []
    env = {"ODD_CLAUDE_DATA": os.path.join(s.base, "data")}
    d = real_integration_deps(s.home, env, logs.append)
    assert d.home == s.home and d.env is env
    assert d.is_broad_dir(s.home) and not d.is_broad_dir(s.cwd)
    assert d.is_trusted(s.cwd) is False and d.has_index(s.cwd) is False
    nd = real_integration_deps(s.home, {"ODD_CLAUDE_DATA": "relative"}, logs.append)
    nd.launch_warmup(s.cwd)
    nd.launch_registry_refresh(s.cwd)
    assert logs == ["codegraph warm-up not launched: no data dir for the in-flight lock", "skill registry refresh not launched: no data dir for the in-flight lock"]
    explicit = real_integration_deps(s.home, {"ODD_CLAUDE_DATA": "relative"}, logs.append, StateOptions(data_dir=os.path.join(s.base, "d2")))
    from odd_claude.lib.codegraph_trust import trust_project
    trust_project(s.cwd, StateOptions(data_dir=os.path.join(s.base, "d2")))
    assert explicit.is_trusted(s.cwd) is True


def test_real_spawn_child_missing_script_raises():
    with pytest.raises(FileNotFoundError, match="nope.js not found"):
        real_spawn_child(["nope.js"], {})


def test_real_spawn_child_falls_back_to_the_v9_node_cli_when_the_python_module_is_missing(monkeypatch, tmp_path):
    import subprocess

    from odd_claude.lib import session_integrations as si

    calls = []

    class FakePopen:
        pid = 4242

        def __init__(self, argv, **kw):
            calls.append((argv, kw))

    monkeypatch.setattr(si.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(si.importlib.util, "find_spec", lambda m: None)
    node = tmp_path / "node"
    node.write_text("#!/bin/sh\n")
    node.chmod(0o755)
    assert si.real_spawn_child(["skill-registry.js", "--cwd", "/p"], {"PATH": str(tmp_path), "X": "1", "DROP": None}) == 4242
    argv, kw = calls[0]
    assert argv == [str(node), os.path.join(si.module_root(), "dist", "cli", "skill-registry.js"), "--cwd", "/p"]
    assert kw["start_new_session"] is True and kw["stdout"] == subprocess.DEVNULL and kw["env"] == {"PATH": str(tmp_path), "X": "1"}
