"""Verifier probes: gaps the mutation run found in tests/tui/test_flows.py."""
import os

from installer.kit import read
from odd_claude.installer.models import default_selection
from odd_claude.installer.orchestrate import apply_models, backups_of
from odd_claude.installer.payload import active_version
from tui.test_flows import World, drive, menu, name, on_screen, text, until


def test_backups_flow_restores_the_newest_backup_first(tmp_path):  # M06
    w = World(tmp_path)
    w.install()
    claude = w.ctx.paths.claude_dir
    assert apply_models({}, w.home, default_selection("economy")).ok
    agents = os.path.join(claude, "agents")
    mid = {f"agents/{f}": read(os.path.join(agents, f)) for f in os.listdir(agents)}
    assert apply_models({}, w.home, default_selection("max")).ok
    bs = backups_of({}, w.home)
    assert len(bs) == 2
    newest = bs[-1]
    assert set(newest.files) <= set(mid)

    async def s(app, pilot):
        await menu(app, pilot, 3)
        await on_screen(pilot, app, "Backups")
        t = text(app)
        assert t.index(newest.id) < t.index(bs[0].id), "newest first"
        await pilot.press("enter")
        await on_screen(pilot, app, "Complete")
        assert f"restored from {newest.id}" in text(app)

    drive(w.services, s)
    assert all(read(os.path.join(claude, rel)) == mid[rel] for rel in newest.files), "the newest backup (economy state) was restored"


def test_review_blocks_the_run_when_the_plan_failed(tmp_path):  # M22
    w = World(tmp_path)
    w.services.args.source = str(tmp_path / "missing-checkout")

    async def s(app, pilot):
        await menu(app, pilot, 0)
        await pilot.press("enter", "enter", "enter", "enter", "space", "enter")
        await on_screen(pilot, app, "Review")
        await until(pilot, lambda: app.plan is not None, "the plan")
        assert not app.plan.ok and "the plan failed; fix the failed step and go back" in text(app)
        await pilot.press("enter")
        await pilot.pause(0.2)
        assert name(app) == "Review"

    drive(w.services, s)
    assert active_version(w.ctx.paths) is None and not os.path.exists(w.ctx.paths.manifest_path)


def test_up_key_moves_the_menu_cursor(tmp_path):  # M17
    w = World(tmp_path)

    async def s(app, pilot):
        await menu(app, pilot, 0)
        await pilot.press("escape")
        await on_screen(pilot, app, "Welcome")
        await pilot.press("down", "down", "up", "enter")
        await on_screen(pilot, app, "Review")

    drive(w.services, s)


def test_claude_ai_toggle_reaches_settings(tmp_path):  # M26
    w = World(tmp_path)

    async def s(app, pilot):
        await menu(app, pilot, 0)
        await pilot.press("enter", "enter", "enter")
        await on_screen(pilot, app, "Extras")
        await pilot.press("down", "down", "space")
        assert "[ ] Disable claude.ai skills sync" in text(app)
        await pilot.press("enter", "space", "enter")
        await on_screen(pilot, app, "Review")
        await until(pilot, lambda: app.plan is not None, "the plan")
        await pilot.press("enter")
        await on_screen(pilot, app, "Complete")

    drive(w.services, s)
    assert w.settings().get("syncClaudeAiSkills") is not False


def test_purge_resets_when_the_uninstall_flow_is_entered_again(tmp_path):  # M29
    w = World(tmp_path)

    async def s(app, pilot):
        await menu(app, pilot, 4)
        await on_screen(pilot, app, "Confirm")
        await pilot.press("space", "escape")
        await on_screen(pilot, app, "Welcome")
        await pilot.press("down", "down", "down", "down", "enter")
        await on_screen(pilot, app, "Confirm")
        assert "[ ] Also delete the data dir and the backups (purge)" in text(app)

    drive(w.services, s)


def test_models_flow_escape_goes_back_through_its_route(tmp_path):
    w = World(tmp_path)

    async def s(app, pilot):
        await menu(app, pilot, 2)
        await on_screen(pilot, app, "Profile")
        await pilot.press("enter")
        await on_screen(pilot, app, "Models")
        await pilot.press("enter")
        await on_screen(pilot, app, "Review")
        await pilot.press("escape")
        await on_screen(pilot, app, "Models")
        await pilot.press("escape")
        await on_screen(pilot, app, "Profile")
        await pilot.press("escape")
        await on_screen(pilot, app, "Welcome")

    drive(w.services, s)
