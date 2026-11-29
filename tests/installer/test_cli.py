"""Port of cli.spec.ts: the non-interactive front end over a fake machine (claude, gh, uv, brew); stdout, stderr and exit codes per verb."""
import json
import os

import pytest

from installer.kit import make_home
from installer.test_orchestrate import checkout, machine, read
from odd_claude.installer.args import FLAG_SPECS
from odd_claude.installer.cli import CliIo, format_step, run_cli
from odd_claude.installer.models import read_selection
from odd_claude.installer.orchestrate import StepResult, flow_context
from odd_claude.installer.payload import active_version


class Harness:
    def __init__(self, tmp_path, tty=False, start_tui=None):
        self.tmp_path = tmp_path
        self.home = make_home(tmp_path).home
        self.out: list[str] = []
        self.err: list[str] = []
        self.runner, self.calls = machine()
        self.io = CliIo(env={}, homedir=self.home, runner=self.runner, stdout=self.out.append, stderr=self.err.append, is_tty=tty, version="7.7.7", start_tui=start_tui)

    def run(self, *argv):
        return run_cli(list(argv), self.io)

    def source(self):
        return checkout(self.tmp_path)

    def text(self):
        return "".join(self.out)

    def doc(self):
        return json.loads(self.text())

    def clear(self):
        self.out.clear()


@pytest.fixture
def h(tmp_path):
    return Harness(tmp_path)


def installed(h):
    assert h.run("install", "--source", h.source(), "--yes", "--no-deps") == 0
    h.clear()


def test_help_prints_usage_with_every_flag_and_exits_0(h):
    assert h.run("--help") == 0
    assert all(f"--{f.name}" in h.text() for f in FLAG_SPECS) and h.err == []


def test_the_internal_reapply_command_re_applies_prints_one_json_document_with_json_and_is_listed_in_help(h):
    installed(h)
    assert h.run("reapply") == 0
    assert [line.split(" ")[0] for line in h.text().strip().split("\n")] == ["[ok]", "[ok]", "[ok]"]
    h.clear()
    assert h.run("reapply", "--json") == 0
    doc = h.doc()
    assert doc["command"] == "reapply" and [s["id"] for s in doc["steps"]] == ["hooks", "mcp", "extras"]
    h.clear()
    h.run("--help")
    assert "\n  reapply " in h.text()


@pytest.mark.parametrize("extra", [[], ["--dry-run"]], ids=["real", "dry run"])
def test_reapply_without_an_install_fails_before_touching_anything(h, extra):
    assert h.run("reapply", "--json", *extra) == 1
    doc = h.doc()
    assert doc["ok"] is False and doc["steps"][0]["status"] == "failed" and "not installed; run install first" in doc["steps"][0]["detail"]
    assert not any(c["cmd"] == "claude" and "add" in c["args"] for c in h.calls)
    assert not os.path.exists(os.path.join(h.home, ".odd-claude")) and not os.path.exists(os.path.join(h.home, ".claude", "settings.json"))


def test_version_prints_the_version(h):
    assert h.run("--version") == 0 and h.text().strip() == "7.7.7"


def test_an_unknown_flag_exits_2_with_the_error_and_the_usage_on_stderr(h):
    assert h.run("install", "--bogus") == 2
    err = "".join(h.err)
    assert err.startswith("odd-claude: unknown flag --bogus\n\nUsage: odd-claude") and h.out == []


def test_an_invalid_model_exits_2_without_installing_anything(h):
    assert h.run("install", "--source", h.source(), "--yes", "--model", "worker=gpt") == 2
    assert "invalid model \"gpt\"" in "".join(h.err) and not os.path.exists(os.path.join(h.home, ".odd-claude")) and h.calls == []


def test_no_subcommand_without_a_tty_prints_usage_and_exits_2(tmp_path):
    h = Harness(tmp_path, tty=False)
    assert h.run() == 2 and "".join(h.err).startswith("Usage: odd-claude")


def test_no_subcommand_with_a_tty_starts_the_tui_with_the_parsed_flags(tmp_path):
    got = []
    h = Harness(tmp_path, tty=True, start_tui=lambda args, io: got.append(args.source) or 0)
    assert h.run("--source", "/some/dir") == 0 and got == ["/some/dir"]


def test_no_subcommand_with_a_tty_but_no_tui_prints_usage_and_exits_2(tmp_path):
    h = Harness(tmp_path, tty=True)
    assert h.run() == 2 and "".join(h.err).startswith("Usage: odd-claude")


def test_install_dry_run_yes_json_prints_one_json_document_and_writes_nothing(h):
    assert h.run("install", "--source", h.source(), "--dry-run", "--yes", "--json") == 0
    j = h.doc()
    assert [j["ok"], j["command"], j["dryRun"], j["version"]] == [True, "install", True, "9.9.9"]
    assert [s["id"] for s in j["steps"]] == ["migrate", "source", "install", "hooks", "output-style", "mcp", "extras", "deps"]
    assert all(set(s) == {"id", "label", "status", "detail"} for s in j["steps"]) and "summary" in j
    assert not os.path.exists(os.path.join(h.home, ".odd-claude")) and not os.path.exists(os.path.join(h.home, ".claude"))


def test_install_maps_the_flags_to_the_options_and_prints_a_step_line_per_step(h):
    code = h.run("install", "--source", h.source(), "--yes", "--profile", "economy", "--model", "worker=opus", "--no-statusline", "--keep-builtin-plugins", "--keep-claude-ai-skills")
    assert code == 0, "".join(h.err)
    ctx = flow_context({}, h.home)
    sel = read_selection(ctx.paths.data_dir)
    assert (sel["profile"], sel["roles"]["odd-worker"]) == ("custom", "opus")
    assert "model: opus" in read(os.path.join(ctx.paths.claude_dir, "agents", "odd-worker.md")).split("\n")
    s = json.loads(read(ctx.managed.settings_path))
    assert ("statusLine" in s, "syncClaudeAiSkills" in s, s["disableClaudeAiConnectors"], "enabledPlugins" in s) == (False, False, True, False)
    assert any(c["cmd"] == "brew" and c["args"][0] == "install" for c in h.calls), "--yes confirms the dependencies"
    assert "[ok] Install files, models and manifest: v9.9.9 (custom)" in h.text()


def test_no_deps_never_installs_dependencies_and_without_yes_nothing_is_confirmed(tmp_path):
    a = Harness(tmp_path)
    a.run("install", "--source", a.source(), "--no-deps")
    assert not any(c["cmd"] in ("brew", "engram") for c in a.calls)
    b = Harness(tmp_path)
    b.run("install", "--source", b.source())
    assert not any(c["cmd"] == "brew" and c["args"][0] == "install" for c in b.calls)


def test_a_failing_step_exits_1(h):
    assert h.run("install", "--source", os.path.join(h.home, "missing"), "--yes") == 1
    assert "[FAIL] Resolve the payload: --source" in h.text()


def test_status_json_reports_the_installed_version(h):
    installed(h)
    assert h.run("status", "--json") == 0
    j = h.doc()
    assert (j["installedVersion"], j["uv"]["present"], j["command"]) == ("9.9.9", True, "status")
    assert j["paths"]["oddHome"].endswith(".odd-claude")


def test_status_text_lists_uv_instead_of_node(h):
    installed(h)
    assert h.run("status") == 0
    lines = h.text().strip().split("\n")
    assert lines[0] == "odd-claude: v9.9.9" and lines[1].startswith("uv: ") and not any(line.startswith("node") for line in lines)


def test_models_applies_the_selection_to_the_installed_version(h):
    installed(h)
    assert h.run("models", "--profile", "max") == 0
    assert read_selection(flow_context({}, h.home).paths.data_dir)["profile"] == "max"


def test_models_without_a_selection_exits_2(h):
    assert h.run("models") == 2 and "".join(h.err) == "odd-claude: models needs --profile or --model\n"


def test_uninstall_purge_removes_everything_rollback_without_a_previous_version_exits_1_backups_lists(h):
    installed(h)
    assert h.run("rollback") == 1
    h.clear()
    assert h.run("backups", "--json") == 0
    assert isinstance(h.doc()["backups"], list)
    assert h.run("uninstall", "--purge") == 0
    ctx = flow_context({}, h.home)
    assert active_version(ctx.paths) is None and not os.path.exists(ctx.paths.odd_home)


def test_backups_without_any_prints_no_backups(h):
    assert h.run("backups") == 0 and h.text() == "no backups\n"


def test_backups_restore_with_an_unknown_id_exits_1(h):
    assert h.run("backups", "--restore", "nope") == 1
    assert "unknown backup" in h.text() + "".join(h.err)


def test_an_exception_in_a_flow_is_exit_1_with_the_message_on_stderr(h):
    src = h.source()
    with open(os.path.join(src, "payload", "hooks", "hooks.json"), "w") as f:
        f.write("{bad")
    assert h.run("install", "--source", src, "--dry-run", "--no-deps") == 1
    err = "".join(h.err)
    assert err.startswith("odd-claude: Expecting property name") and err.endswith("\n") and err.count("\n") == 1


def test_format_step_marks_each_status():
    assert [format_step(StepResult("a", "Label", s, d)) for s, d in (("ok", ""), ("skipped", "x"), ("warning", "y"), ("failed", "z"))] == ["[ok] Label", "[skip] Label: x", "[warn] Label: y", "[FAIL] Label: z"]
