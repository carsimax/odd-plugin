"""The doctor CLI: exit code follows `ok`, --json prints the schema-1 report; parity of the shared items is in test_diff_doctor."""
import json
import platform

from odd_claude.cli.doctor import doctor_cli
from odd_claude.lib.doctor import DoctorDeps


def deps(tools: dict[str, str], tmp_path) -> DoctorDeps:
    return DoctorDeps(exec=lambda cmd, args: tools.get(cmd), env={"ODD_CLAUDE_DATA": str(tmp_path)}, python_version=platform.python_version(), version="1.2.3",
                      installed_plugins=lambda: None, installed_version=lambda: None, hooks_installed=lambda: None, is_writable=lambda p: True)


def test_exit_1_when_a_required_tool_is_missing_and_0_when_present(tmp_path):
    bad = doctor_cli(["--json"], deps({}, tmp_path))
    rep = json.loads(bad.stdout)
    assert bad.exit_code == 1 and rep["schema"] == 1 and rep["version"] == "1.2.3" and rep["ok"] is False and rep["requiredMissing"]
    tools = {"git": "git version 2.43.0", "uv": "uv 0.13.0", "python": "Python 3.14.0"}
    good = doctor_cli(["--json"], deps(tools, tmp_path))
    assert json.loads(good.stdout)["requiredMissing"] == [] and good.exit_code == 0
    text = doctor_cli([], deps(tools, tmp_path))
    assert text.exit_code == 0 and text.stdout.startswith("odd-claude doctor (v1.2.3)")
