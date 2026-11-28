"""S2: the menu and each of the 5 flows (install, models, update, uninstall, backups) driven to completion with Textual's pilot in a sandbox HOME, asserting the files, manifest,
backups and messages they produce. The flows run on the in-process fake machine of the installer tests (fake claude/gh/uv/brew/npm; never the real ones); the install flow also runs once against the
real `uv` and the fake `claude`/`gh` binaries of the e2e sandbox and must write the same manifest.json as `odd-claude install` (ignoring only `installedAt`)."""
import asyncio
import json
import os
import shutil
import threading
import time
from pathlib import Path

import pytest
from textual.widgets import Static

from installer.kit import make_home, read
from installer.test_e2e import Sandbox, make_checkout
from installer.test_orchestrate import CHILD, checkout, install, machine, reapply_call
from installer.update_kit import make_release, ok
from odd_claude.installer.args import parse_args
from odd_claude.installer.cli import CliIo
from odd_claude.installer.extras import DEFAULT_EXTRAS
from odd_claude.installer.mcp import default_runner
from odd_claude.installer.models import default_selection, read_selection
from odd_claude.installer.orchestrate import FullResult, StepResult, apply_models, backups_of, flow_context
from odd_claude.installer.payload import active_version
from odd_claude.tui.app import OddApp
from odd_claude.tui.services import create_services


class World:
    """A sandbox home under tmp_path with a fake machine; the checkout (version 9.9.9) is the install source."""

    def __init__(self, tmp_path, argv=(), release=None):
        self.home = make_home(tmp_path).home
        assert Path(self.home).resolve().is_relative_to(Path(tmp_path).resolve()), "the flows must never run against the real HOME"
        self.source = checkout(tmp_path)
        self.runner, self.calls = machine(rel=release, fail_on=lambda c: ok(CHILD) if reapply_call(c) else None)
        self.ctx = flow_context({}, self.home)
        parsed = parse_args(["--source", self.source, *argv])
        assert parsed.ok
        io = CliIo(env={}, homedir=self.home, runner=self.runner, stdout=lambda s: None, stderr=lambda s: None, is_tty=False, version="1.0.0")
        self.services = create_services(io, parsed.args)

    def install(self):
        assert install(self.home, {}, self.source, runner=self.runner).ok

    def settings(self):
        return json.loads(read(os.path.join(self.ctx.paths.claude_dir, "settings.json")))

    def manifest(self):
        return json.loads(read(self.ctx.paths.manifest_path))


def name(app):
    return type(app.screen).__name__


def text(app):
    return "\n".join(str(w.render()) for w in app.screen.query(Static))


async def until(pilot, cond, what, timeout=60.0):
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, f"timed out waiting for {what}"
        await pilot.pause(0.02)


async def on_screen(pilot, app, screen):
    await until(pilot, lambda: name(app) == screen, screen)


def drive(services, scenario, initial=None):
    async def go():
        app = OddApp(services, initial)
        async with app.run_test(size=(140, 45)) as pilot:
            await scenario(app, pilot)
        return app

    return asyncio.run(go())


async def menu(app, pilot, index):
    await until(pilot, lambda: name(app) == "Welcome" and "checking the installation" not in text(app), "the welcome detection")
    await pilot.press(*["down"] * index, "enter")


# ---------------------------------------------------------------- menu


def test_the_menu_lists_the_v9_items_and_shows_the_installation(tmp_path):
    w = World(tmp_path)

    async def s(app, pilot):
        await until(pilot, lambda: "not installed" in text(app), "detection")
        t = text(app)
        items = ("Install", "Update", "Configure models", "Manage backups", "Uninstall", "Quit")
        assert [t.index(x) for x in items] == sorted(t.index(x) for x in items)
        assert "up/down move  enter select  q quit" in t and "odd-claude | Welcome" in t.replace("\n", " ")

    drive(w.services, s)
    w.install()
    drive(w.services, lambda app, pilot: until(pilot, lambda: "installed v9.9.9" in text(app), "the installed version"))


def test_quit_item_and_q_exit_with_code_0(tmp_path):
    w = World(tmp_path)

    async def via_item(app, pilot):
        await menu(app, pilot, 5)

    assert drive(w.services, via_item).return_code == 0

    async def via_q(app, pilot):
        await pilot.press("down", "q")

    assert drive(w.services, via_q).return_code == 0


# ---------------------------------------------------------------- install


def test_install_flow_writes_the_chosen_models_and_extras(tmp_path):
    w = World(tmp_path)

    async def s(app, pilot):
        await menu(app, pilot, 0)
        await on_screen(pilot, app, "Detection")
        assert "uv" in text(app) and "odd-claude" in text(app) and "not installed" in text(app) and "1/6" in text(app)
        await pilot.press("enter")
        await on_screen(pilot, app, "Profile")
        assert "balanced" in text(app) and "(default)" in text(app) and "keep the current models and edit each one" in text(app)
        await pilot.press("escape")
        await on_screen(pilot, app, "Detection")
        await pilot.press("enter", "enter")  # Profile: balanced
        await on_screen(pilot, app, "Models")
        await pilot.press("down", "right")  # odd-verify: opus -> haiku (wraps)
        assert "profile custom" in text(app).replace("\n", " ")
        await pilot.press("enter")
        await on_screen(pilot, app, "Extras")
        await until(pilot, lambda: "discovering" not in text(app), "builtin discovery")
        assert "Disable alpha@builtin" in text(app) and "(protected)" in text(app)
        await pilot.press("space")  # status line off
        assert "[ ] Status line (with the odd version)" in text(app)
        await pilot.press("enter")
        await on_screen(pilot, app, "Deps")
        assert "missing: brew install" in text(app) and "Install the missing dependencies" in text(app)
        await pilot.press("space", "enter")  # do not install the dependencies
        await on_screen(pilot, app, "Review")
        await until(pilot, lambda: app.plan is not None, "the dry-run plan")
        assert "file:" in text(app)
        assert active_version(w.ctx.paths) is None, "the plan writes nothing"
        await pilot.press("enter")
        await on_screen(pilot, app, "Complete")
        assert "Done" in text(app) and "Restart Claude Code so the hooks, agents and MCP servers load." in text(app)
        await pilot.press("enter")
        await on_screen(pilot, app, "Welcome")

    drive(w.services, s)
    assert active_version(w.ctx.paths) == "9.9.9"
    m = w.manifest()
    assert m["models"]["profile"] == "custom" and m["models"]["roles"]["odd-verify"] == "haiku" and m["oddVersion"] == "9.9.9"
    cfg = w.settings()
    assert "statusLine" not in cfg and cfg["syncClaudeAiSkills"] is False and cfg["enabledPlugins"]["alpha@builtin"] is False
    assert not any(c["cmd"] == "brew" and c["args"][0] == "install" for c in w.calls)
    assert read_selection(w.ctx.paths.data_dir)["roles"]["odd-verify"] == "haiku"


def test_install_flow_installs_the_missing_dependencies_when_confirmed(tmp_path):
    w = World(tmp_path)

    async def s(app, pilot):
        await menu(app, pilot, 0)
        await pilot.press("enter", "enter", "enter", "enter", "enter")  # detection, profile, models, extras, deps (on by default)
        await on_screen(pilot, app, "Review")
        await until(pilot, lambda: app.plan is not None, "the plan")
        await pilot.press("enter")
        await on_screen(pilot, app, "Complete")

    drive(w.services, s)
    assert [c["args"] for c in w.calls if c["cmd"] == "brew" and c["args"][0] == "install"] == [["install", "gentleman-programming/tap/engram"]]
    assert ["install", "-g", "@colbymchenry/codegraph"] in [c["args"] for c in w.calls if c["cmd"] == "npm"]


# ---------------------------------------------------------------- models


def test_models_flow_applies_the_profile_to_the_installed_version(tmp_path):
    w = World(tmp_path)
    w.install()
    assert read_selection(w.ctx.paths.data_dir)["profile"] == "balanced"

    async def s(app, pilot):
        await menu(app, pilot, 2)
        await on_screen(pilot, app, "Profile")
        await pilot.press("down", "enter")  # economy
        await on_screen(pilot, app, "Models")
        await pilot.press("enter")
        await on_screen(pilot, app, "Review")
        assert "apply profile economy to the installed version:" in text(app)
        await pilot.press("enter")
        await on_screen(pilot, app, "Complete")
        assert "Done" in text(app) and "Apply the model selection" in text(app) and "economy:" in text(app)

    drive(w.services, s)
    assert read_selection(w.ctx.paths.data_dir)["profile"] == "economy" and w.manifest()["models"]["profile"] == "economy"


# ---------------------------------------------------------------- update


def test_update_flow_plans_then_installs_the_new_release(tmp_path):
    w = World(tmp_path, ["--force"], release=make_release(tmp_path, "9.9.10"))
    w.install()

    async def s(app, pilot):
        await menu(app, pilot, 1)
        await on_screen(pilot, app, "Review")
        await until(pilot, lambda: app.plan is not None, "the update plan")
        assert active_version(w.ctx.paths) == "9.9.9", "the plan is a dry run"
        await pilot.press("enter")
        await on_screen(pilot, app, "Complete")
        assert "Done" in text(app)

    drive(w.services, s)
    assert active_version(w.ctx.paths) == "9.9.10" and w.manifest()["oddVersion"] == "9.9.10"
    assert len([c for c in w.calls if reapply_call(c)]) == 1


# ---------------------------------------------------------------- uninstall


@pytest.mark.parametrize("purge", [False, True])
def test_uninstall_flow_removes_the_installation_and_purges_only_when_asked(tmp_path, purge):
    w = World(tmp_path)
    w.install()
    assert os.path.exists(w.ctx.paths.manifest_path)

    async def s(app, pilot):
        await menu(app, pilot, 4)
        await on_screen(pilot, app, "Confirm")
        assert "[ ] Also delete the data dir and the backups (purge)" in text(app)
        if purge:
            await pilot.press("space")
            assert "[x] Also delete the data dir and the backups (purge)" in text(app)
        await pilot.press("enter")
        await on_screen(pilot, app, "Complete")
        assert "Done" in text(app) and "Restart Claude Code to drop the hooks and the odd output style." in text(app)

    drive(w.services, s)
    assert not os.path.exists(w.ctx.paths.manifest_path) and active_version(w.ctx.paths) is None
    assert "hooks" not in w.settings() or not w.settings()["hooks"]
    assert os.path.exists(w.ctx.paths.odd_home) is (not purge)


# ---------------------------------------------------------------- backups


def test_backups_flow_restores_the_chosen_backup(tmp_path):
    w = World(tmp_path)
    w.install()
    claude = w.ctx.paths.claude_dir

    def snapshot():
        return {rel: read(os.path.join(claude, "agents", rel)) for rel in sorted(os.listdir(os.path.join(claude, "agents")))}

    before = {f"agents/{k}": v for k, v in snapshot().items()}
    assert backups_of({}, w.home) == []
    assert apply_models({}, w.home, default_selection("economy")).ok  # rewrites the agent files, so the installer backs the old ones up
    backups = backups_of({}, w.home)
    assert len(backups) == 1
    chosen = backups[0]
    changed = [rel for rel in chosen.files if read(os.path.join(claude, rel)) != before[rel]]
    assert changed and set(chosen.files) <= set(before)

    async def s(app, pilot):
        await menu(app, pilot, 3)
        await on_screen(pilot, app, "Backups")
        assert chosen.id in text(app) and f"{len(chosen.files)} files" in text(app)
        await pilot.press("enter")
        await on_screen(pilot, app, "Complete")
        assert "Restore backup" in text(app) and f"{len(chosen.files)} files restored from {chosen.id}" in text(app) and "Restart Claude Code to pick up the restored files." in text(app)
        await pilot.press("enter")
        await on_screen(pilot, app, "Backups")  # complete goes back to the backups list

    drive(w.services, s)
    assert all(read(os.path.join(claude, rel)) == before[rel] for rel in chosen.files)
    assert len(backups_of({}, w.home)) == 2, "restoring backs up the files it overwrites"


def test_backups_flow_with_no_backups_says_so_and_restores_nothing(tmp_path):
    w = World(tmp_path)

    async def s(app, pilot):
        await menu(app, pilot, 3)
        await on_screen(pilot, app, "Backups")
        assert "No backups yet. They are made before odd-claude changes a file." in text(app)
        await pilot.press("enter")
        await pilot.pause(0.1)
        assert name(app) == "Backups"

    drive(w.services, s)
    assert not os.path.exists(w.ctx.paths.claude_dir)


# ---------------------------------------------------------------- running state


class Slow:
    """A services stub whose run blocks until released, then fails: the Installing screen locks the keys and a failure ends on Complete."""

    def __init__(self, inner):
        self.inner, self.gate, self.reqs = inner, threading.Event(), []

    def __getattr__(self, n):
        return getattr(self.inner, n)

    def run(self, req, on_step):
        self.reqs.append(req)
        on_step(StepResult("a", "First step", "ok", "fine"))
        self.gate.wait(30)
        raise RuntimeError("boom")


def test_installing_locks_the_keys_and_a_failing_run_ends_on_complete_with_the_error(tmp_path):
    w = World(tmp_path)
    slow = Slow(w.services)

    async def s(app, pilot):
        await menu(app, pilot, 4)
        await pilot.press("enter")
        await on_screen(pilot, app, "Installing")
        await until(pilot, lambda: "First step" in text(app), "the live step")
        await pilot.press("q", "escape", "enter")
        await pilot.pause(0.1)
        assert name(app) == "Installing" and app.return_code is None and "working, please wait" in text(app)
        slow.gate.set()
        await on_screen(pilot, app, "Complete")
        assert "Finished with errors" in text(app) and "boom" in text(app) and "Nothing else was changed after the failed step." in text(app)

    drive(slow, s)
    assert [(r.flow, r.purge) for r in slow.reqs] == [("uninstall", False)]


# ---------------------------------------------------------------- S2: same manifest as the CLI


@pytest.mark.skipif(shutil.which("uv") is None, reason="uv is needed for the source install")
def test_install_flow_manifest_equals_the_cli_install_ignoring_installed_at(tmp_path):
    """Same sandbox paths for both runs (file contents embed them): the CLI installs, is purged, then the TUI installs the same source with the same selections."""
    sb = Sandbox(str(tmp_path))
    assert Path(sb.home).resolve().is_relative_to(Path(tmp_path).resolve())
    for tool in ("brew", "npm", "engram", "codegraph"):  # never reachable from the sandbox PATH
        p = os.path.join(sb.bin, tool)
        with open(p, "w") as f:
            f.write("#!/bin/sh\nexit 127\n")
        os.chmod(p, 0o755)
    src = make_checkout(tmp_path, "src", "10.0.0")
    paths = flow_context(sb.env, sb.home).paths

    r = sb.installer("install", "--source", src, "--yes", "--no-deps", "--json")
    assert r.returncode == 0, r.stdout + r.stderr
    cli = json.loads(read(paths.manifest_path))
    r = sb.installer("uninstall", "--purge", "--json")
    assert r.returncode == 0 and not os.path.exists(sb.odd_home) and not os.path.exists(paths.manifest_path), r.stdout + r.stderr

    io = CliIo(env=sb.env, homedir=sb.home, runner=default_runner, stdout=lambda s: None, stderr=lambda s: None, is_tty=False, version="1.0.0")
    parsed = parse_args(["--source", src])
    assert parsed.ok

    async def s(app, pilot):
        await menu(app, pilot, 0)
        await pilot.press("enter", "enter", "enter")  # detection, profile (balanced), models
        await on_screen(pilot, app, "Extras")
        await until(pilot, lambda: "discovering" not in text(app), "builtin discovery")
        await pilot.press("enter")
        await on_screen(pilot, app, "Deps")
        await pilot.press("space", "enter")
        await on_screen(pilot, app, "Review")
        await until(pilot, lambda: app.plan is not None, "the plan")
        await pilot.press("enter")
        await until(pilot, lambda: name(app) == "Complete", "the install", timeout=600)
        assert "Done" in text(app)

    drive(create_services(io, parsed.args), s)
    tui = json.loads(read(paths.manifest_path))
    assert tui.pop("installedAt") and cli.pop("installedAt")
    assert tui == cli and tui["oddVersion"] == "10.0.0" and tui["files"]
    assert active_version(paths) == "10.0.0"


# ---------------------------------------------------------------- parity with v9 services.ts and screens.tsx


def test_force_reaches_the_update_plan_and_run_but_not_the_install(tmp_path, monkeypatch):
    """v9 services.ts passes `args.force` to the update dry run and the update run only."""
    from odd_claude.tui import services as S
    from odd_claude.tui.services import RunRequest

    seen = {}
    monkeypatch.setattr(S, "run_update_flow", lambda o, on_step=None: seen.setdefault("update", []).append((o.force, o.dry_run)) or FullResult(ok=True))
    monkeypatch.setattr(S, "run_full_install", lambda o, on_step=None: seen.setdefault("install", []).append(o.force) or FullResult(ok=True))
    monkeypatch.setattr(S, "plan_full_install", lambda o: seen.setdefault("plan", []).append(o.force) or FullResult(ok=True))
    w = World(tmp_path, ["--force"])
    sel, ex = default_selection(), DEFAULT_EXTRAS
    w.services.plan(RunRequest("update", sel, ex, False, False))
    w.services.run(RunRequest("update", sel, ex, False, False), lambda s: None)
    w.services.run(RunRequest("install", sel, ex, False, False), lambda s: None)
    w.services.plan(RunRequest("install", sel, ex, False, False))
    assert seen == {"update": [(True, True), (True, False)], "install": [False], "plan": [False]}


def test_the_review_screen_shows_the_v9_hint(tmp_path):
    w = World(tmp_path)
    w.install()

    async def s(app, pilot):
        await menu(app, pilot, 2)
        await pilot.press("enter", "enter")
        await on_screen(pilot, app, "Review")
        assert "enter run  esc back  q quit" in text(app)

    drive(w.services, s)
