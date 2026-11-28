"""The status CLI: always exits 0, read-only, json and text; parity is in test_diff_status."""
import json
import os

from odd_claude.cli.status import status_cli
from odd_claude.lib.status import StatusDeps


def run(argv, data):
    return status_cli(argv, StatusDeps(plugin_version="1.2.3", env={"ODD_CLAUDE_DATA": str(data)}, hooks=lambda: ["Stop"]))


def test_json_report_and_text_exit_0_and_write_nothing(tmp_path):
    j = run(["--json", "--session", "s1"], tmp_path)
    r = json.loads(j.stdout)
    assert j.exit_code == 0 and r["pluginVersion"] == "1.2.3" and r["hooks"] == ["Stop"] and r["session"]["id"] == "s1" and r["session"]["origin"] == "flag"
    assert j.stdout == json.dumps(r, indent=2, ensure_ascii=False)
    t = run([], tmp_path)
    assert t.exit_code == 0 and t.stdout.startswith("odd-claude")
    assert os.listdir(tmp_path) == []
