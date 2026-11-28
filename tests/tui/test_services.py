"""Port of tui/src/services.spec.ts: the update service re-applies through the new version's installer, exactly once."""
from installer.kit import make_home
from installer.test_orchestrate import CHILD, checkout, install, machine, reapply_call
from installer.update_kit import make_release, ok
from odd_claude.installer.args import parse_args
from odd_claude.installer.cli import CliIo
from odd_claude.installer.extras import DEFAULT_EXTRAS
from odd_claude.installer.models import default_selection
from odd_claude.tui.services import RunRequest, create_services


def test_update_re_applies_through_the_new_versions_installer_exactly_once(tmp_path):
    home = make_home(tmp_path).home
    install(home, {}, checkout(tmp_path))
    runner, calls = machine(rel=make_release(tmp_path, "9.9.10"), fail_on=lambda c: ok(CHILD) if reapply_call(c) else None)
    parsed = parse_args(["update", "--force"])
    assert parsed.ok
    io = CliIo(env={}, homedir=home, runner=runner, stdout=lambda s: None, stderr=lambda s: None, is_tty=False, version="1.0.0")
    r = create_services(io, parsed.args).run(RunRequest("update", default_selection(), DEFAULT_EXTRAS, False, False), lambda s: None)
    assert r.ok is True
    assert len([c for c in calls if reapply_call(c)]) == 1
