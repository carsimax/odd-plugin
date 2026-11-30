"""Port of orchestrate.spec.ts plus the v10 additions: source installs through a fake uv, update re-applied through the new venv python, the v9-shape rewrite on rollback and
the S4 survival of unrelated settings.json entries across install, update and uninstall. Fake runner only: never the real claude, gh, uv, brew or npm."""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile

import pytest

from installer.kit import make_home, make_source, put, read
from installer.update_kit import fail, gh_runner, make_release, ok
from odd_claude.installer import orchestrate as O
from odd_claude.installer.managed_settings import read_odd_state
from odd_claude.installer.mcp import RunResult
from odd_claude.installer.models import build_selection, default_selection, read_selection, write_profile_state
from odd_claude.installer.orchestrate import (
    BaseOptions, InstallFlowOptions, UninstallFlowOptions, UpdateFlowOptions, apply_models, backups_of, detect, flow_context, layout_shape, plan_full_install, run_full_install,
    run_full_uninstall, run_rollback, run_update_flow,
)
from odd_claude.installer.payload import active_version
from odd_claude.lib.version import plugin_version

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
BUILTINS = json.dumps([
    {"id": "alpha@builtin", "scope": "user", "enabled": True},
    {"id": "cc-plugin-sec-default@builtin", "scope": "user", "enabled": True},
    {"id": "managed-one@builtin", "scope": "managed", "enabled": True},
    {"id": "someone@market", "scope": "user", "enabled": True},
])
MUTATING = ["claude mcp add", "claude mcp remove", "claude plugin uninstall", "claude plugin marketplace remove", "brew install", "npm install", "engram setup", "gh release download", "uv build", "uv venv", "uv pip"]


def machine(plugin_ids=(), fail_on=None, rel=None, extra=None):
    """A fake machine: claude, gh, uv, brew and npm answer; engram and codegraph are missing. `fail_on(call)` may answer first. `rel` serves a fixture release through gh/tar.
    `uv build` writes a wheel, `uv venv` creates venv/bin/python (what the real uv would leave behind). Accepts `timeout` like the default runner."""
    calls: list[dict] = []
    served = gh_runner(rel)[0] if rel else None

    def runner(cmd, args, env=None, timeout=None):
        c = {"cmd": cmd, "args": list(args)}
        calls.append(c)
        for hook in (fail_on, extra):
            r = hook(c) if hook else None
            if r:
                return r
        key = " ".join([cmd, *args])
        if cmd == "claude" and args[:2] == ["plugin", "list"]:
            return ok(json.dumps([*({"id": i} for i in plugin_ids), *json.loads(BUILTINS)]))
        if cmd == "claude" and args[:2] == ["plugin", "marketplace"]:
            return ok("[]")
        if cmd == "claude" and args[:2] == ["mcp", "get"]:
            return fail("No MCP server named x found")
        if (cmd == "engram" and args[0] == "version") or (cmd == "codegraph" and args[0] == "--version"):
            return fail("not found", 127)
        if key == "gh auth status":
            return ok("logged in")
        if cmd == "uv" and args[0] == "build":
            out = args[args.index("--out-dir") + 1]
            put(out, "odd_claude-1.0.0-py3-none-any.whl", "wheel\n")
            return ok()
        if cmd == "uv" and args[0] == "venv":
            put(args[-1], "bin/python", "")
            return ok()
        if served and cmd in ("gh", "tar"):
            return served(cmd, args, env)
        return ok()

    return runner, calls


def checkout(base, version="9.9.9", hooks=None):
    """A `--source` tree: the release payload under `payload/` plus a pyproject.toml carrying the version."""
    root = tempfile.mkdtemp(prefix="odd-checkout-", dir=str(base))
    os.rename(make_source(base), os.path.join(root, "payload"))
    put(root, "pyproject.toml", f'[project]\nname = "odd-claude"\nversion = "{version}"\n')
    if hooks is not None:
        put(root, "payload/hooks/hooks.json", json.dumps(hooks))
    return root


def snapshot(d, base=None, out=None):
    base = base or d
    out = [] if out is None else out
    if not os.path.exists(d):
        return out
    for e in sorted(os.scandir(d), key=lambda e: e.name):
        if e.is_symlink():
            out.append(f"{e.path[len(base):]} -> {os.readlink(e.path)}")
        elif e.is_dir():
            snapshot(e.path, base, out)
        else:
            out.append(f"{e.path[len(base):]}:{open(e.path, 'rb').read()!r}")
    return sorted(out)


def ids(steps):
    return [s.id for s in steps]


def step(r, id_):
    return next(s for s in r.steps if s.id == id_)


def setup(tmp_path):
    h = make_home(tmp_path)
    return h.home, {}, checkout(tmp_path), flow_context({}, h.home)


def install(home, env, source, runner=None, **kw):
    return run_full_install(InstallFlowOptions(env=env, homedir=home, runner=runner or machine()[0], source=source, deps=False, **kw))


def is_mutating(c):
    return any(" ".join([c["cmd"], *c["args"]]).startswith(m) for m in MUTATING)


# ---------------------------------------------------------------- run_full_install


def test_runs_the_steps_in_order_and_reports_each_through_on_step(tmp_path):
    home, env, source, ctx = setup(tmp_path)
    seen = []
    r = run_full_install(InstallFlowOptions(env=env, homedir=home, runner=machine()[0], source=source, confirm_dep=lambda a: True), lambda s: seen.append(s.id))
    assert ids(r.steps) == ["migrate", "source", "install", "hooks", "output-style", "mcp", "extras", "deps"]
    assert seen == ids(r.steps)
    assert (r.ok, r.version, step(r, "source").status) == (True, "9.9.9", "ok")
    assert active_version(ctx.paths) == "9.9.9"
    assert os.path.exists(os.path.join(ctx.paths.versions_dir, "9.9.9", "venv", "bin", "python"))


def test_dry_run_writes_nothing_and_runs_no_mutating_command(tmp_path):
    home, env, source, _ = setup(tmp_path)
    before = snapshot(home)
    runner, calls = machine(plugin_ids=["odd-claude@odd-claude"])
    r = plan_full_install(InstallFlowOptions(env=env, homedir=home, runner=runner, source=source, confirm_dep=lambda a: True))
    assert snapshot(home) == before
    assert (r.dry_run, r.ok) == (True, True) and r.plan is not None
    assert "file: " in r.summary and " create" in r.summary
    assert not [c for c in calls if is_mutating(c)]
    assert "would uninstall plugin odd-claude@odd-claude" in step(r, "migrate").detail
    assert "engram: would install" in step(r, "deps").detail


def test_dry_run_with_a_release_source_checks_but_never_downloads(tmp_path):
    home, env, _, _ = setup(tmp_path)
    runner, calls = machine(rel=make_release(tmp_path, "9.9.10"))
    before = snapshot(home)
    r = run_full_install(InstallFlowOptions(env=env, homedir=home, runner=runner, dry_run=True))
    assert (r.ok, r.version, r.plan) == (True, "9.9.10", None)
    assert snapshot(home) == before
    assert not any(c["args"][:2] == ["release", "download"] for c in calls)


def test_a_failed_source_stops_the_dependent_steps_and_is_reported_not_raised(tmp_path):
    home, env, _, _ = setup(tmp_path)
    r = run_full_install(InstallFlowOptions(env=env, homedir=home, runner=machine()[0], source=os.path.join(home, "no-such-dir")))
    assert r.ok is False and step(r, "source").status == "failed"
    assert "has no pyproject.toml" in step(r, "source").detail
    for id_ in ("install", "hooks", "output-style", "mcp", "extras", "deps"):
        assert (step(r, id_).status, "source failed" in step(r, id_).detail) == ("skipped", True)
    assert not os.path.exists(os.path.join(home, ".odd-claude"))


def test_a_failed_release_check_is_a_failed_source_step(tmp_path):
    home, env, _, _ = setup(tmp_path)
    runner, _ = machine(fail_on=lambda c: fail("gh: not logged in") if c["cmd"] == "gh" and c["args"][0] == "release" else None)
    r = run_full_install(InstallFlowOptions(env=env, homedir=home, runner=runner))
    assert step(r, "source").status == "failed" and "not logged in" in step(r, "source").detail


def test_a_settings_json_that_is_not_json_fails_hooks_and_output_style_but_stays_untouched_and_later_steps_run(tmp_path):
    home, env, source, ctx = setup(tmp_path)
    os.makedirs(ctx.paths.claude_dir)
    put(ctx.paths.claude_dir, "settings.json", "{ not json")
    r = install(home, env, source)
    assert r.ok is False
    assert [step(r, i).status for i in ("hooks", "output-style", "mcp", "deps")] == ["failed", "failed", "ok", "skipped"]
    assert read(ctx.managed.settings_path) == "{ not json"


def test_migrates_from_the_plugin_first_uninstalls_it_and_carries_its_profile_over(tmp_path):
    home, env, source, ctx = setup(tmp_path)
    write_profile_state(os.path.join(home, ".claude", "plugins", "data", "odd-claude-odd-claude"), build_selection("economy"))
    runner, calls = machine(plugin_ids=["odd-claude@odd-claude"])
    r = install(home, env, source, runner)
    uninstall_at = next(i for i, c in enumerate(calls) if " ".join(c["args"]) == "plugin uninstall odd-claude@odd-claude")
    first_mcp = next(i for i, c in enumerate(calls) if c["args"][0] == "mcp")
    assert 0 <= uninstall_at < first_mcp
    assert r.steps[0].status == "ok"
    assert read_selection(ctx.paths.data_dir)["profile"] == "economy"


def test_a_plugin_that_cannot_be_uninstalled_is_a_warning_the_install_goes_on(tmp_path):
    home, env, source, _ = setup(tmp_path)
    runner, _ = machine(plugin_ids=["odd-claude@odd-claude"], fail_on=lambda c: fail("denied") if c["args"][:2] == ["plugin", "uninstall"] else None)
    r = install(home, env, source, runner)
    assert (r.steps[0].status, "denied" in r.steps[0].detail, r.ok) == ("warning", True, True)


def test_reinstalling_without_a_selection_keeps_the_stored_one(tmp_path):
    home, env, source, ctx = setup(tmp_path)
    install(home, env, source, selection=build_selection("economy"))
    install(home, env, source)
    assert read_selection(ctx.paths.data_dir)["profile"] == "economy"


def test_deps_are_only_installed_when_confirmed(tmp_path):
    home, env, source, _ = setup(tmp_path)
    a_runner, a_calls = machine()
    run_full_install(InstallFlowOptions(env=env, homedir=home, runner=a_runner, source=source))
    assert not any(c["cmd"] == "brew" and c["args"][0] == "install" for c in a_calls)
    b_runner, b_calls = machine()
    r = run_full_install(InstallFlowOptions(env=env, homedir=home, runner=b_runner, source=source, confirm_dep=lambda a: True))
    assert any(c["cmd"] == "brew" and c["args"][0] == "install" for c in b_calls)
    assert step(r, "deps").status == "ok"


def test_no_deps_skips_the_step_without_detection_or_install_calls(tmp_path):
    home, env, source, _ = setup(tmp_path)
    runner, calls = machine()
    r = run_full_install(InstallFlowOptions(env=env, homedir=home, runner=runner, source=source, deps=False, confirm_dep=lambda a: True))
    assert step(r, "deps").status == "skipped"
    assert not any(c["cmd"] in ("brew", "engram") for c in calls)


def test_a_source_without_pyproject_is_a_failed_source_step_with_the_exact_message(tmp_path):
    home, env, _, _ = setup(tmp_path)
    bare = make_source(tmp_path)
    r = run_full_install(InstallFlowOptions(env=env, homedir=home, runner=machine()[0], source=bare))
    assert step(r, "source").detail == f"--source {bare} has no pyproject.toml (expected the repository root)"


def test_a_failed_venv_build_fails_the_install_step_and_the_lock_is_released(tmp_path):
    home, env, source, ctx = setup(tmp_path)
    runner, _ = machine(fail_on=lambda c: fail("no python 3.14") if c["cmd"] == "uv" and c["args"][0] == "venv" else None)
    r = install(home, env, source, runner)
    assert (r.ok, step(r, "install").status, "no python 3.14" in step(r, "install").detail) == (False, "failed", True)
    assert step(r, "hooks").status == "skipped"
    assert not os.path.exists(os.path.join(ctx.paths.odd_home, ".lock"))


def test_installs_from_a_release_with_the_wheel_in_the_venv(tmp_path):
    home, env, _, ctx = setup(tmp_path)
    runner, calls = machine(rel=make_release(tmp_path, "9.9.10"))
    r = run_full_install(InstallFlowOptions(env=env, homedir=home, runner=runner, deps=False))
    assert (r.ok, r.version, active_version(ctx.paths)) == (True, "9.9.10", "9.9.10")
    assert "checksums verified" in step(r, "source").detail
    pip = next(c for c in calls if c["cmd"] == "uv" and c["args"][:2] == ["pip", "install"])
    assert pip["args"][-1].endswith("odd_claude-9.9.10-py3-none-any.whl")


# ---------------------------------------------------------------- run_full_uninstall


def test_uninstall_runs_in_reverse_order_and_never_touches_the_dependencies(tmp_path):
    home, env, source, ctx = setup(tmp_path)
    run_full_install(InstallFlowOptions(env=env, homedir=home, runner=machine()[0], source=source, confirm_dep=lambda a: True))
    runner, calls = machine()
    seen = []
    r = run_full_uninstall(UninstallFlowOptions(env=env, homedir=home, runner=runner), lambda s: seen.append(s.id))
    assert seen == ["extras", "mcp", "output-style", "hooks", "files"] and r.ok
    assert not any(c["cmd"] in ("brew", "npm", "engram") for c in calls)
    assert [c["args"][-1] for c in calls if c["args"][1:2] == ["remove"]] == ["odd-review", "codegraph"]
    assert active_version(ctx.paths) is None


def test_uninstall_keeps_working_on_an_old_state_file_that_still_lists_odd_peers(tmp_path):
    home, env, source, ctx = setup(tmp_path)
    install(home, env, source)
    state = json.loads(read(ctx.managed.state_path))
    put(ctx.paths.odd_home, "settings-state.json", json.dumps({**state, "mcp": {"added": ["odd-review", "odd-peers", "codegraph"]}}))
    runner, calls = machine()
    assert run_full_uninstall(UninstallFlowOptions(env=env, homedir=home, runner=runner)).ok
    assert [c["args"][-1] for c in calls if c["args"][1:2] == ["remove"]] == ["odd-review", "odd-peers", "codegraph"]


def test_uninstall_dry_run_writes_nothing_and_removes_nothing(tmp_path):
    home, env, source, _ = setup(tmp_path)
    install(home, env, source)
    before = snapshot(home)
    runner, calls = machine()
    r = run_full_uninstall(UninstallFlowOptions(env=env, homedir=home, runner=runner, dry_run=True, purge=True))
    assert snapshot(home) == before and r.dry_run
    assert not any(c["args"][1:2] == ["remove"] for c in calls)


def test_without_purge_keeps_data_and_backups_with_purge_removes_them_and_the_odd_home(tmp_path):
    home, env, source, ctx = setup(tmp_path)
    install(home, env, source)
    run_full_uninstall(UninstallFlowOptions(env=env, homedir=home, runner=machine()[0]))
    assert os.path.exists(ctx.paths.data_dir)
    run_full_uninstall(UninstallFlowOptions(env=env, homedir=home, runner=machine()[0], purge=True))
    assert not os.path.exists(ctx.paths.odd_home)


def test_purge_also_removes_the_v9_bin_dir_so_the_odd_home_is_gone(tmp_path):
    home, env, source, ctx = setup(tmp_path)
    install(home, env, source)
    put(ctx.paths.odd_home, "bin/odd-claude.mjs", "// v9 bundle\n")
    run_full_uninstall(UninstallFlowOptions(env=env, homedir=home, runner=machine()[0], purge=True))
    assert not os.path.exists(ctx.paths.odd_home)


# ---------------------------------------------------------------- end to end with the real payload tree


def test_installs_hooks_output_style_status_line_models_and_manifest_and_uninstall_restores_settings_json(tmp_path):
    home, env, _, ctx = setup(tmp_path)
    os.makedirs(ctx.paths.claude_dir)
    original = {"theme": "dark", "outputStyle": "Explanatory", "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo foreign"}]}]}, "enabledPlugins": {"someone@market": True}}
    original_text = json.dumps(original, indent=2) + "\n"
    put(ctx.paths.claude_dir, "settings.json", original_text)
    m, calls = machine()
    r = run_full_install(InstallFlowOptions(env=env, homedir=home, runner=m, source=REPO, selection=build_selection("balanced"), confirm_dep=lambda a: True))
    assert r.ok, [s for s in r.steps if s.status == "failed"]
    s = json.loads(read(ctx.managed.settings_path))
    assert s["outputStyle"] == "odd"
    assert "statusline/statusline.sh" in s["statusLine"]["command"]
    assert (s["disableClaudeAiConnectors"], s["syncClaudeAiSkills"], s["syncClaudeAiPlugins"]) == (True, False, False)
    assert s["enabledPlugins"]["alpha@builtin"] is False and "cc-plugin-sec-default@builtin" not in s["enabledPlugins"] and s["enabledPlugins"]["someone@market"] is True
    assert len(s["hooks"]) == 9
    assert any(h["command"] == "echo foreign" for g in s["hooks"]["Stop"] for h in g["hooks"])
    assert all(f'venv/bin/python" -m odd_claude.hooks.run {e}' in h["command"] for e, gs in s["hooks"].items() for g in gs for h in g["hooks"] if h["command"] != "echo foreign")
    assert 'model: sonnet' in read(os.path.join(ctx.paths.claude_dir, "agents", "odd-worker.md")).split("\n")
    assert "model: haiku" in read(os.path.join(ctx.paths.claude_dir, "agents", "odd-explore.md")).split("\n")
    manifest = json.loads(read(ctx.paths.manifest_path))
    assert manifest["files"]["agents/odd-worker.md"] and manifest["oddVersion"] == plugin_version(REPO)
    assert any(c["cmd"] == "brew" and c["args"][0] == "install" for c in calls)
    assert [c["args"][4] for c in calls if c["args"][:2] == ["mcp", "add"]] == ["odd-review", "codegraph"]
    review = next(c for c in calls if c["args"][:2] == ["mcp", "add"] and c["args"][4] == "odd-review")
    assert review["args"][6:] == [os.path.join(ctx.paths.current_link, "venv", "bin", "python"), "-m", "odd_claude.mcp.review_server"]

    u = run_full_uninstall(UninstallFlowOptions(env=env, homedir=home, runner=machine()[0]))
    assert u.ok, u.steps
    assert read(ctx.managed.settings_path) == original_text
    assert not os.path.exists(os.path.join(ctx.paths.claude_dir, "agents", "odd-worker.md")) and not os.path.exists(ctx.paths.manifest_path)


# ---------------------------------------------------------------- S4: unrelated settings.json entries


FOREIGN = {
    "theme": "dark",
    "permissions": {"allow": ["Bash(ls:*)", "Read(~/x)"], "deny": ["Bash(rm:*)"]},
    "hooks": {
        "Stop": [{"hooks": [{"type": "command", "command": "echo foreign-stop"}]}],
        "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "echo foreign-pre", "timeout": 5}]}],
        "Notification": [{"hooks": [{"type": "command", "command": "echo foreign-note"}]}],
    },
    "mcpServers": {"mine": {"command": "my-server", "args": ["--x"]}},
    "env": {"B": "2", "A": "1"},
    "enabledPlugins": {"someone@market": True, "z@market": False},
}


def survives(settings):
    """Every unrelated entry is equal in value; foreign hook groups keep their relative order; unrelated top-level keys keep theirs."""
    for k in ("theme", "permissions", "mcpServers", "env"):
        assert settings[k] == FOREIGN[k], k
    for event, groups in FOREIGN["hooks"].items():
        assert settings["hooks"][event][: len(groups)] == groups, event
    assert [k for k in settings["enabledPlugins"] if k in FOREIGN["enabledPlugins"]] == list(FOREIGN["enabledPlugins"])
    assert {k: settings["enabledPlugins"][k] for k in FOREIGN["enabledPlugins"]} == FOREIGN["enabledPlugins"]
    assert [k for k in settings if k in FOREIGN] == list(FOREIGN)


def seeded(tmp_path):
    home, env, _, ctx = setup(tmp_path)
    source = checkout(tmp_path, hooks={"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "x"}]}], "SessionStart": [{"hooks": [{"type": "command", "command": "x"}]}]}})
    os.makedirs(ctx.paths.claude_dir)
    put(ctx.paths.claude_dir, "settings.json", json.dumps(FOREIGN, indent=2) + "\n")
    return home, env, source, ctx


def test_install_keeps_unrelated_settings_entries(tmp_path):
    home, env, source, ctx = seeded(tmp_path)
    r = install(home, env, source)
    assert r.ok, r.steps
    s = json.loads(read(ctx.managed.settings_path))
    survives(s)
    assert s["outputStyle"] == "odd" and "SessionStart" in s["hooks"] and len(s["hooks"]["Stop"]) == 2


def test_update_keeps_unrelated_settings_entries(tmp_path):
    home, env, source, ctx = seeded(tmp_path)
    install(home, env, source)
    rel = make_release(tmp_path, "9.9.10")
    runner, _ = machine(rel=rel)
    r = run_update_flow(UpdateFlowOptions(env=env, homedir=home, runner=runner, force=True))
    assert (r.status, r.ok) == ("updated", True)
    survives(json.loads(read(ctx.managed.settings_path)))


def test_uninstall_keeps_unrelated_settings_entries_and_restores_the_file(tmp_path):
    home, env, source, ctx = seeded(tmp_path)
    original = read(ctx.managed.settings_path)
    install(home, env, source)
    assert run_full_uninstall(UninstallFlowOptions(env=env, homedir=home, runner=machine()[0])).ok
    survives(json.loads(read(ctx.managed.settings_path)))
    assert read(ctx.managed.settings_path) == original


# ---------------------------------------------------------------- apply_models


def test_apply_models_rewrites_the_agent_model_lines_and_the_stored_profile(tmp_path):
    home, env, source, ctx = setup(tmp_path)
    install(home, env, source)
    r = apply_models(env, home, build_selection("balanced", {"odd-worker": "opus"}))
    assert r.ok
    assert "model: opus" in read(os.path.join(ctx.paths.claude_dir, "agents", "odd-worker.md")).split("\n")
    sel = read_selection(ctx.paths.data_dir)
    assert (sel["roles"]["odd-worker"], sel["profile"]) == ("opus", "custom")


def test_apply_models_fails_clearly_when_nothing_is_installed(tmp_path):
    home, env, _, _ = setup(tmp_path)
    r = apply_models(env, home, default_selection())
    assert r.ok is False and "not installed" in r.steps[0].detail


# ---------------------------------------------------------------- odd-peers retirement


def legacy(ctx):
    os.makedirs(os.path.join(ctx.paths.data_dir, "peers", "mailbox"))
    put(ctx.paths.data_dir, "peers/grants.json", "{}")
    put(ctx.paths.odd_home, "settings-state.json", json.dumps({"version": 1, "mcp": {"added": ["odd-review", "odd-peers"]}}))


def has_peers(c):
    return ok("odd-peers:\n  Scope: User") if c["cmd"] == "claude" and c["args"][:3] == ["mcp", "get", "odd-peers"] else None


def removed(calls):
    return [c["args"][-1] for c in calls if c["args"][:2] == ["mcp", "remove"]]


def test_install_removes_our_recorded_odd_peers_and_the_peers_directory(tmp_path):
    home, env, source, ctx = setup(tmp_path)
    legacy(ctx)
    runner, calls = machine(fail_on=has_peers)
    r = install(home, env, source, runner)
    assert removed(calls) == ["odd-peers"]
    assert not any(c["args"][1:2] == ["add"] and "odd-peers" in c["args"] for c in calls)
    assert "odd-peers: removed" in step(r, "mcp").detail
    assert "odd-peers" not in json.loads(read(ctx.managed.state_path))["mcp"]["added"]
    assert not os.path.exists(os.path.join(ctx.paths.data_dir, "peers"))


def test_update_removes_our_recorded_odd_peers_and_the_peers_directory(tmp_path):
    home, env, source, ctx = setup(tmp_path)
    install(home, env, source)
    legacy(ctx)
    runner, calls = machine(rel=make_release(tmp_path, "9.9.10"), fail_on=has_peers)
    r = run_update_flow(UpdateFlowOptions(env=env, homedir=home, runner=runner, force=True))
    assert r.status == "updated" and removed(calls) == ["odd-peers"]
    assert "odd-peers" not in json.loads(read(ctx.managed.state_path))["mcp"]["added"]
    assert not os.path.exists(os.path.join(ctx.paths.data_dir, "peers"))


def test_install_removes_the_stale_odd_peers_skill_we_installed_earlier(tmp_path):
    home, env, source, ctx = setup(tmp_path)
    install(home, env, source)
    content = "---\nname: odd-peers\n---\n"
    skill = os.path.join(ctx.paths.claude_dir, "skills", "odd-peers", "SKILL.md")
    put(os.path.dirname(skill), "SKILL.md", content)
    manifest = json.loads(read(ctx.paths.manifest_path))
    manifest["files"]["skills/odd-peers/SKILL.md"] = hashlib.sha256(content.encode()).hexdigest()
    put(ctx.paths.odd_home, "manifest.json", json.dumps(manifest))
    install(home, env, source)
    assert not os.path.exists(skill) and not os.path.exists(os.path.dirname(skill))
    assert "skills/odd-peers/SKILL.md" not in json.loads(read(ctx.paths.manifest_path))["files"]


def test_a_dry_run_keeps_the_peers_directory_and_the_recorded_odd_peers_and_removes_nothing(tmp_path):
    home, env, source, ctx = setup(tmp_path)
    legacy(ctx)
    runner, calls = machine(fail_on=has_peers)
    run_full_install(InstallFlowOptions(env=env, homedir=home, runner=runner, source=source, deps=False, dry_run=True))
    assert os.path.exists(os.path.join(ctx.paths.data_dir, "peers", "grants.json"))
    assert "odd-peers" in json.loads(read(ctx.managed.state_path))["mcp"]["added"]
    assert removed(calls) == []


def test_install_without_a_recorded_odd_peers_never_removes_one(tmp_path):
    home, env, source, _ = setup(tmp_path)
    runner, calls = machine()
    install(home, env, source, runner)
    assert removed(calls) == []


# ---------------------------------------------------------------- update and rollback


def test_updates_re_applies_hooks_mcp_and_extras_with_the_saved_options_then_rolls_back(tmp_path):
    home, env, source, ctx = setup(tmp_path)
    install(home, env, source, extras=O.ExtrasOptions(False, {"connectors": False, "skills": True, "plugins": True}, {"mode": "keep"}))
    seen = []
    r = run_update_flow(UpdateFlowOptions(env=env, homedir=home, runner=machine(rel=make_release(tmp_path, "9.9.10"))[0], force=True), lambda s: seen.append(s.id))
    assert r.status == "updated" and seen == ["update", "hooks", "mcp", "extras"]
    assert active_version(ctx.paths) == "9.9.10"
    s = json.loads(read(ctx.managed.settings_path))
    assert ("statusLine" in s, "disableClaudeAiConnectors" in s, s["syncClaudeAiSkills"]) == (False, False, False), "saved extras: no status line"
    back = run_rollback(BaseOptions(env=env, homedir=home, runner=machine()[0]))
    assert back.ok and active_version(ctx.paths) == "9.9.9"
    assert run_rollback(BaseOptions(env=env, homedir=home, runner=machine()[0])).ok is False


def reapply_call(c):
    return c["cmd"].endswith(os.path.join("versions", "9.9.10", "venv", "bin", "python")) and c["args"][:3] == ["-m", "odd_claude.installer", "reapply"]


CHILD = json.dumps({"ok": True, "command": "reapply", "steps": [{"id": "hooks", "label": "Hooks", "status": "ok", "detail": "from child"}, {"id": "mcp", "label": "MCP", "status": "ok", "detail": "odd-peers: removed"}]})


def update_with_child(tmp_path, answer, **kw):
    home, env, source, _ = setup(tmp_path)
    install(home, env, source)
    runner, calls = machine(rel=make_release(tmp_path, "9.9.10"), fail_on=lambda c: answer() if reapply_call(c) else None)
    seen = []
    r = run_update_flow(UpdateFlowOptions(env={"PYTHONPATH": "/leak", "PATH": "/bin", **env}, homedir=home, runner=runner, force=True, reapply_in_new_version=True, **kw), seen.append)
    return r, seen, calls


def test_re_applies_through_the_new_versions_venv_python_not_in_process(tmp_path):
    r, seen, calls = update_with_child(tmp_path, lambda: ok(CHILD))
    assert r.ok is True and ids(seen) == ["update", "hooks", "mcp"] and seen[1].detail == "from child"
    spawned = [c for c in calls if reapply_call(c)]
    assert len(spawned) == 1 and spawned[0]["args"] == ["-m", "odd_claude.installer", "reapply", "--json"]
    assert not any(c["cmd"] == "claude" and c["args"][:2] == ["mcp", "add"] for c in calls), "nothing re-applied in-process"


def test_a_failed_step_reported_by_the_new_installer_fails_the_update(tmp_path):
    bad = json.dumps({"ok": False, "command": "reapply", "steps": [{"id": "hooks", "label": "Hooks", "status": "failed", "detail": "nope"}]})
    r, _, _ = update_with_child(tmp_path, lambda: RunResult(1, bad, ""))
    assert r.ok is False


def _raise(e):
    raise e


@pytest.mark.parametrize("answer", [lambda: fail("unknown command reapply", 2), lambda: _raise(OSError("spawn ENOENT"))], ids=["old installer without reapply", "spawn error"])
def test_falls_back_to_the_in_process_re_apply_with_a_warning_when_the_new_installer_cannot_run(tmp_path, answer):
    r, seen, _ = update_with_child(tmp_path, answer)
    assert r.ok is True and ids(seen) == ["update", "reapply", "hooks", "mcp", "extras"] and seen[1].status == "warning"


def test_a_reapply_spawn_that_times_out_is_a_failed_step_with_no_in_process_fallback(tmp_path):
    r, seen, calls = update_with_child(tmp_path, lambda: _raise(subprocess.TimeoutExpired("python", 300)))
    assert r.ok is False and ids(seen) == ["update", "reapply"] and seen[1].status == "failed"
    assert "v9.9.10 installer timed out after 300 s" in seen[1].detail and "could not start" not in seen[1].detail
    assert not any(c["cmd"] == "claude" and c["args"][0] == "mcp" for c in calls)


def test_the_reapply_child_gets_the_sandbox_home_and_none_of_the_parents_import_path(tmp_path):
    seen_env = {}

    home, env, source, _ = setup(tmp_path)
    install(home, env, source)
    runner, _ = machine(rel=make_release(tmp_path, "9.9.10"))

    def spying(cmd, args, env=None, timeout=None):
        if cmd.endswith("venv/bin/python") and args[2:3] == ["reapply"]:
            seen_env.update(env or {}, timeout=timeout)
            return ok(CHILD)
        return runner(cmd, args, env=env, timeout=timeout)

    run_update_flow(UpdateFlowOptions(env={"PYTHONPATH": "/leak", "PYTHONHOME": "/leak", "KEEP": "1"}, homedir=home, runner=spying, force=True, reapply_in_new_version=True))
    assert (seen_env["HOME"], seen_env["KEEP"], seen_env["timeout"]) == (home, "1", 300) and "PYTHONPATH" not in seen_env and "PYTHONHOME" not in seen_env


def test_a_dry_run_spawns_nothing(tmp_path):
    home, env, source, _ = setup(tmp_path)
    install(home, env, source)
    runner, calls = machine(rel=make_release(tmp_path, "9.9.10"))
    r = run_update_flow(UpdateFlowOptions(env=env, homedir=home, runner=runner, force=True, dry_run=True, reapply_in_new_version=True))
    assert r.status == "dry-run" and not any(reapply_call(c) for c in calls)


def test_reports_up_to_date_and_a_failed_check_as_steps(tmp_path):
    home, env, source, _ = setup(tmp_path)
    install(home, env, source)
    same = run_update_flow(UpdateFlowOptions(env=env, homedir=home, runner=machine(rel=make_release(tmp_path, "9.9.9"))[0]))
    assert (same.status, same.steps[0].status) == ("up-to-date", "skipped")
    bad = run_update_flow(UpdateFlowOptions(env=env, homedir=home, runner=lambda c, a, env=None, timeout=None: fail("no gh"), force=True))
    assert (bad.ok, bad.steps[0].status) == (False, "failed")


# ---------------------------------------------------------------- rollback to a v9 layout


V9_HOOKS = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "x"}]}], "SessionStart": [{"hooks": [{"type": "command", "command": "x"}]}]}}


def with_v9_version(tmp_path, v9="9.1.0"):
    """An installed v10 (9.9.9) next to a staged v9 layout version: dist/hooks/run.js, no venv."""
    home, env, source, ctx = setup(tmp_path)
    src = checkout(tmp_path, hooks=V9_HOOKS)
    install(home, env, src)
    shutil.copytree(os.path.join(ctx.paths.versions_dir, "9.9.9"), os.path.join(ctx.paths.versions_dir, v9), ignore=shutil.ignore_patterns("venv", ".wheel-sha256"))
    put(os.path.join(ctx.paths.versions_dir, v9), "dist/hooks/run.js", "// v9\n")
    return home, env, ctx, v9


def test_layout_shape_tells_a_v9_dir_from_a_v10_one(tmp_path):
    home, env, ctx, v9 = with_v9_version(tmp_path)
    assert (layout_shape(ctx.paths, v9), layout_shape(ctx.paths, "9.9.9")) == ("v9", "v10")


def test_rollback_to_a_v9_layout_rewrites_hooks_and_the_odd_review_registration_to_the_v9_shape(tmp_path):
    home, env, ctx, v9 = with_v9_version(tmp_path)
    runner, calls = machine()
    r = run_rollback(BaseOptions(env=env, homedir=home, runner=runner), to=v9)
    assert r.ok and ids(r.steps) == ["rollback", "hooks", "mcp"] and active_version(ctx.paths) == v9
    cmds = [h["command"] for g in json.loads(read(ctx.managed.settings_path))["hooks"]["SessionStart"] for h in g["hooks"]]
    assert cmds == [f'node "{ctx.paths.current_link}/dist/hooks/run.js" SessionStart']
    review = [c for c in calls if c["args"][:2] == ["mcp", "add"] and c["args"][4] == "odd-review"]
    assert [c["args"][6:] for c in review] == [["node", f"{ctx.paths.current_link}/dist/mcp/review-server.js"]]
    assert os.path.exists(os.path.join(ctx.paths.versions_dir, v9, "dist", "hooks", "run.js")), "the v9 version dir is never restaged"
    assert not os.path.exists(os.path.join(ctx.paths.versions_dir, v9, "venv"))


def test_rollback_to_a_v10_version_keeps_the_python_shape(tmp_path):
    home, env, source, ctx = setup(tmp_path)
    install(home, env, checkout(tmp_path, hooks=V9_HOOKS))
    install(home, env, checkout(tmp_path, "9.9.10", hooks=V9_HOOKS))
    r = run_rollback(BaseOptions(env=env, homedir=home, runner=machine()[0]))
    assert r.ok and active_version(ctx.paths) == "9.9.9"
    cmds = [h["command"] for g in json.loads(read(ctx.managed.settings_path))["hooks"]["SessionStart"] for h in g["hooks"]]
    assert cmds == [f'"{ctx.paths.current_link}/venv/bin/python" -m odd_claude.hooks.run SessionStart']


def test_a_failed_rollback_rewrites_nothing(tmp_path):
    home, env, source, ctx = setup(tmp_path)
    install(home, env, source)
    runner, calls = machine()
    r = run_rollback(BaseOptions(env=env, homedir=home, runner=runner), to="1.2.3")
    assert (r.ok, ids(r.steps)) == (False, ["rollback"]) and not calls
    assert "is not installed" in r.steps[0].detail


# ---------------------------------------------------------------- detect and backups


def test_detect_reports_uv_claude_gh_deps_installed_version_and_the_plugin(tmp_path):
    home, env, source, _ = setup(tmp_path)
    m, _ = machine(plugin_ids=["odd-claude@odd-claude"])
    before = detect(env, home, m)
    assert before.uv["present"] is True and before.claude["present"] is True
    assert before.gh == {"present": True, "authenticated": True}
    assert (before.deps["engram"], before.deps["brew"], before.installed_version, before.plugin_ids, before.selection["profile"]) == (False, True, None, ["odd-claude@odd-claude"], "balanced")
    install(home, env, source)
    assert detect(env, home, m).installed_version == "9.9.9"


def test_a_missing_claude_cli_is_reported_not_raised(tmp_path):
    home, env, _, _ = setup(tmp_path)

    def runner(cmd, args, env=None):
        raise OSError("spawn ENOENT")

    d = detect(env, home, runner)
    assert (d.claude["present"], d.plugin_ids, d.gh["present"], d.uv["present"]) == (False, None, False, False)


def test_lists_the_backups_made_by_a_reinstall_over_an_edited_file(tmp_path):
    home, env, source, ctx = setup(tmp_path)
    install(home, env, source)
    put(source, "payload/agents/odd-worker.md", "---\nname: odd-worker\ndescription: changed\n---\nnew body\n")
    install(home, env, source)
    assert len(backups_of(env, home)) >= 1 and os.path.exists(ctx.paths.backups_dir)


# ---------------------------------------------------------------- plugin migration state and the install lock


def test_copies_plugin_state_before_the_uninstall_deletes_the_data_dir_honouring_claude_config_dir(tmp_path):
    home, _, source, _ = setup(tmp_path)
    claude_dir = os.path.join(home, "custom-claude")
    env = {"CLAUDE_CONFIG_DIR": claude_dir}
    plugin_data = os.path.join(claude_dir, "plugins", "data", "odd-claude-odd-claude")
    write_profile_state(plugin_data, build_selection("economy"))

    def uninstall_deletes(c):
        if c["args"][:2] == ["plugin", "uninstall"]:
            shutil.rmtree(plugin_data)
            return ok("")

    runner, _ = machine(plugin_ids=["odd-claude@odd-claude"], fail_on=uninstall_deletes)
    install(home, env, source, runner)
    assert read_selection(flow_context(env, home).paths.data_dir)["profile"] == "economy"


def test_a_held_lock_stops_install_and_update_with_a_clear_message_and_writes_nothing_a_stale_lock_is_replaced(tmp_path):
    home, env, source, ctx = setup(tmp_path)
    lock = os.path.join(ctx.paths.odd_home, ".lock")
    os.makedirs(ctx.paths.odd_home)
    put(ctx.paths.odd_home, ".lock", f"{os.getpid()}\n")
    runner = machine()[0]
    r = install(home, env, source, runner)
    assert r.ok is False and "another odd-claude install or update is running" in r.steps[0].detail and r.steps[0].detail.endswith(f"(or remove {lock} if it crashed)")
    assert active_version(ctx.paths) is None
    u = run_update_flow(UpdateFlowOptions(env=env, homedir=home, runner=runner))
    assert u.ok is False and "another odd-claude install or update is running" in u.steps[0].detail
    assert read(lock) == f"{os.getpid()}\n"
    put(ctx.paths.odd_home, ".lock", "2147483646\n")
    assert install(home, env, source, runner).ok is True
    assert not os.path.exists(lock)


def test_a_corrupt_settings_state_fails_the_update_flow_stays_untouched_and_releases_the_lock(tmp_path):
    home, env, source, ctx = setup(tmp_path)
    install(home, env, source)
    put(ctx.paths.odd_home, "settings-state.json", "{nope")
    u = run_update_flow(UpdateFlowOptions(env=env, homedir=home, runner=machine(rel=make_release(tmp_path, "9.9.10"))[0], force=True))
    assert u.ok is False
    assert "not valid JSON" in "\n".join(x.detail for x in u.steps)
    assert read(ctx.managed.state_path) == "{nope" and not os.path.exists(os.path.join(ctx.paths.odd_home, ".lock"))


def test_an_uncreatable_lock_is_a_failed_lock_step_not_a_raise(tmp_path):
    home, env, source, ctx = setup(tmp_path)
    os.makedirs(os.path.dirname(ctx.paths.odd_home), exist_ok=True)
    put(os.path.dirname(ctx.paths.odd_home), os.path.basename(ctx.paths.odd_home), "a file, not a dir")
    r = install(home, env, source)
    assert r.ok is False and r.steps[0].id == "lock" and "cannot create the lock" in r.steps[0].detail


def test_a_lock_of_a_run_that_wrote_nothing_leaves_no_odd_home_behind(tmp_path):
    home, env, _, ctx = setup(tmp_path)
    r = run_full_install(InstallFlowOptions(env=env, homedir=home, runner=machine()[0], source=os.path.join(home, "nope")))
    assert r.ok is False and not os.path.exists(ctx.paths.odd_home)


def test_dry_run_reports_the_rewrite_of_our_recorded_odd_review(tmp_path):
    home, env, source, ctx = setup(tmp_path)
    put(ctx.paths.odd_home, "settings-state.json", json.dumps({"version": 1, "mcp": {"added": ["odd-review"]}}))
    runner, _ = machine(fail_on=lambda c: ok("odd-review:\n  Scope: User") if c["cmd"] == "claude" and c["args"][:3] == ["mcp", "get", "odd-review"] else None)
    before = snapshot(home)
    r = plan_full_install(InstallFlowOptions(env=env, homedir=home, runner=runner, source=source, confirm_dep=lambda a: True))
    assert "would register odd-review (rewrite)" in step(r, "mcp").detail
    assert snapshot(home) == before


# ---------------------------------------------------------------- S6g: the retired deny profile is removed on update, only when odd wrote it


def _seed_deny_rules(ctx, user_rules, record):
    """The rules an older `setup --deny-profile install` wrote (when `record`), on top of the user's own."""
    from odd_claude.lib.setup_fs import SetupOptions, apply_deny_profile

    os.makedirs(ctx.paths.claude_dir, exist_ok=True)
    put(ctx.paths.claude_dir, "settings.json", json.dumps({"permissions": {"deny": user_rules}}, indent=2) + "\n")
    if record:
        assert apply_deny_profile(SetupOptions(ctx.managed.settings_path, ctx.paths.data_dir), "install").status == "applied"


def test_update_removes_the_deny_profile_rules_odd_claude_wrote_and_keeps_the_users_own(tmp_path):
    from odd_claude.lib.deny_profile import DENY_PROFILE_RULES
    from odd_claude.lib.setup_fs import read_deny_owned

    home, env, source, ctx = setup(tmp_path)
    install(home, env, source)
    _seed_deny_rules(ctx, ["Bash(rm *)", "Bash(git push *)"], record=True)
    assert set(DENY_PROFILE_RULES) <= set(json.loads(read(ctx.managed.settings_path))["permissions"]["deny"])
    seen = []
    r = run_update_flow(UpdateFlowOptions(env=env, homedir=home, runner=machine(rel=make_release(tmp_path, "9.9.10"))[0], force=True), lambda s: seen.append(s.id))
    assert r.status == "updated" and "deny-profile" in seen
    assert json.loads(read(ctx.managed.settings_path))["permissions"]["deny"] == ["Bash(rm *)", "Bash(git push *)"]
    assert read_deny_owned(ctx.paths.data_dir) == []


def test_update_leaves_deny_rules_alone_when_the_state_does_not_record_that_odd_claude_wrote_them(tmp_path):
    from odd_claude.lib.deny_profile import DENY_PROFILE_RULES

    home, env, source, ctx = setup(tmp_path)
    install(home, env, source)
    mine = [*DENY_PROFILE_RULES, "Bash(rm *)"]
    _seed_deny_rules(ctx, mine, record=False)
    seen = []
    r = run_update_flow(UpdateFlowOptions(env=env, homedir=home, runner=machine(rel=make_release(tmp_path, "9.9.10"))[0], force=True), lambda s: seen.append(s.id))
    assert r.status == "updated" and "deny-profile" not in seen
    assert json.loads(read(ctx.managed.settings_path))["permissions"]["deny"] == mine


# ---------------------------------------------------------------- install.sh --version: a cached older "latest" must not win


def _seed_latest_cache(home, version):
    import time
    from odd_claude.installer.managed_settings import write_odd_state
    from odd_claude.installer.release import release_repo
    state = flow_context({}, home).managed.state_path
    write_odd_state(state, {"update": {"checkedAt": int(time.time() * 1000), "repo": release_repo({}), "version": version, "assets": []}})


def test_a_fresh_cached_latest_older_than_the_running_version_is_refreshed_not_installed(tmp_path):
    home, env, _, ctx = setup(tmp_path)
    _seed_latest_cache(home, "0.0.1")
    runner, calls = machine(rel=make_release(tmp_path, "99.0.0"))
    r = run_full_install(InstallFlowOptions(env=env, homedir=home, runner=runner, deps=False))
    assert (r.ok, r.version, active_version(ctx.paths)) == (True, "99.0.0", "99.0.0")
    assert any(c["args"][:2] == ["release", "view"] for c in calls)


def test_a_fresh_cached_latest_not_older_than_the_running_version_is_still_used_without_a_check(tmp_path):
    home, env, _, ctx = setup(tmp_path)
    _seed_latest_cache(home, "99.0.0")
    runner, calls = machine(rel=make_release(tmp_path, "99.0.0"))
    r = run_full_install(InstallFlowOptions(env=env, homedir=home, runner=runner, deps=False))
    assert (r.ok, r.version) == (True, "99.0.0")
    assert not any(c["args"][:2] == ["release", "view"] for c in calls)
