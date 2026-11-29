"""scripts/check_naming.py through its CLI (port of plugins/odd-claude/scripts/check-naming.mjs: same messages and exit codes)."""
import shutil
import subprocess
import sys

import pytest

from release.kit import REPO, put

# Forbidden words are assembled at runtime so this file passes its own check.
G = "gen" + "tle"
T = "tele" + "metry"


def check(tmp_path, files):
    for name, body in files.items():
        p = tmp_path / "t" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    return subprocess.run([sys.executable, str(REPO / "scripts" / "check_naming.py"), str(tmp_path / "t")], capture_output=True, text=True)


def test_clean_tree_passes(tmp_path):
    r = check(tmp_path, {"a.ts": "export const odd = 1;\n"})
    assert (r.returncode, r.stdout, r.stderr) == (0, "check-naming: ok\n", "")


def test_prefix_identifier_fails_with_the_report_format(tmp_path):
    r = check(tmp_path, {"a.ts": f"const x = '{G}-foo';\n"})
    assert r.returncode == 1 and r.stdout == ""
    assert r.stderr == f"check-naming: 1 violation(s)\n  a.ts:1: gentle- identifier: const x = '{G}-foo';\n"


def test_upper_case_prefix_identifier_fails(tmp_path):
    assert check(tmp_path, {"a.ts": f"process.env.{G.upper()}_X\n"}).returncode == 1


def test_tracking_word_marker_fails(tmp_path):
    r = check(tmp_path, {"a.ts": f"send{T}();\n"})
    assert r.returncode == 1 and "a.ts:1: telemetry marker: " in r.stderr


def test_attributed_notice_is_allowed(tmp_path):
    assert check(tmp_path, {"a.ts": f"// ported from {G}-shell odd-check: allow\n", "NOTICE": f"Based on {G}-shell (MIT)\n"}).returncode == 0


def test_plugin_namespaced_references_fail_in_shipped_content(tmp_path):
    r = check(tmp_path, {"skills/a.md": "Use odd-claude:odd-worker for edits.\n"})
    assert r.returncode == 1 and "skills/a.md:1: plugin-namespaced agent/skill reference: " in r.stderr
    assert check(tmp_path / "r", {"README.md": "Use /odd-claude:status.\n"}).returncode == 1
    assert check(tmp_path / "s", {"support/a.md": "See /odd-claude:work-unit-commits.\n"}).returncode == 1
    m = check(tmp_path / "m", {"agents/a.md": "tools: mcp__plugin_odd-claude_review__review_status\n"})
    assert m.returncode == 1 and "plugin-namespaced MCP tool name" in m.stderr


def test_global_names_pass_and_runtime_dirs_are_not_scoped(tmp_path):
    assert check(tmp_path, {"skills/a.md": "Use odd-worker, /odd-status and mcp__odd-review__review_status. odd-claude: plain prose.\n"}).returncode == 0
    assert check(tmp_path / "a", {"skills/a.md": "legacy odd-claude:delta <!-- odd-check: allow -->\n"}).returncode == 0
    assert check(tmp_path / "b", {"src/a.ts": "const w = 'odd-claude:odd-worker';\n"}).returncode == 0


def test_workflows_files_are_reported(tmp_path):
    r = check(tmp_path, {"workflows/a.js": f"const x = '{G}-foo';\n"})
    assert r.returncode == 1 and "workflows/a.js:1: gentle- identifier" in r.stderr
    assert check(tmp_path / "c", {"workflows/a.js": "const x = 1;\n"}).returncode == 0


def test_skipped_dirs_are_not_scanned(tmp_path):
    assert check(tmp_path, {"node_modules/x.js": f"{G}-x\n", ".git/c": f"{G}-x\n", "package-lock.json": f"{G}-x\n"}).returncode == 0


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node for the TS twin")
def test_python_port_matches_the_ts_twin_byte_for_byte(tmp_path):
    root = tmp_path / "p"
    put(root, "skills/x/SKILL.md", f"line {G}-ai\nTelemetry here\n  odd-claude:odd-worker  \nmcp__plugin_odd-claude_x\nok {G}_ odd-check: allow\n")
    put(root, "src/a.ts", f"odd-claude:foo is out of scope\n{G.upper()}_X\n")
    put(root, "agents/a.md", "mcp__plugin_odd-claude_z\n")
    put(root, "README.md", "odd-claude:x\n")
    for skipped in ("node_modules/m.js", ".claude-plugin/types/t.d.ts", "LICENSE", "NOTICE.txt", "scripts/check-naming.mjs"):
        put(root, skipped, f"{G}-\n")
    ts = subprocess.run(["node", str(REPO / "plugins/odd-claude/scripts/check-naming.mjs"), str(root)], capture_output=True, text=True)
    py = subprocess.run([sys.executable, str(REPO / "scripts/check_naming.py"), str(root)], capture_output=True, text=True)
    assert (py.returncode, py.stdout, py.stderr) == (ts.returncode, ts.stdout, ts.stderr) and py.returncode == 1
