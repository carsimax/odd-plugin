"""Black-box tests of the naming check script."""
import os
import re
import shutil
import tempfile
from pathlib import Path

from .impl import run as run_entry

# Forbidden words are assembled at runtime so this file passes its own check.
G = "gen" + "tle"
T = "tele" + "metry"


def run(files: dict[str, str]):
    d = tempfile.mkdtemp(prefix="odd-naming-")
    try:
        for name, body in files.items():
            p = Path(d, name)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(body)
        return run_entry("check-naming", [d])
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_clean_tree_passes():
    """clean tree passes"""
    r = run({"a.py": "odd = 1\n"})
    assert r.returncode == 0
    assert re.search(r"check-naming: ok", r.stdout)


def test_prefix_identifier_fails():
    """prefix identifier fails"""
    r = run({"a.py": f"x = '{G}-foo'\n"})
    assert r.returncode == 1
    assert re.search(r"a\.py:1: .* identifier", r.stderr)


def test_upper_case_prefix_identifier_fails():
    """upper-case prefix identifier fails"""
    assert run({"a.py": f"os.environ.{G.upper()}_X\n"}).returncode == 1


def test_tracking_word_marker_fails():
    """tracking-word marker fails"""
    r = run({"a.py": f"send_{T}()\n"})
    assert r.returncode == 1
    assert re.search(r" marker", r.stderr)


def test_attributed_notice_is_allowed():
    """attributed notice is allowed"""
    r = run({"a.py": f"# ported from {G}-shell odd-check: allow\n", "NOTICE": f"Based on {G}-shell (MIT)\n"})
    assert r.returncode == 0


def test_plugin_namespaced_agent_or_skill_reference_fails():
    """plugin-namespaced agent or skill reference fails in shipped content"""
    r = run({"skills/a.md": "Use odd-claude:odd-worker for edits.\n"})
    assert r.returncode == 1
    assert re.search(r"skills/a\.md:1: plugin-namespaced agent/skill reference", r.stderr)
    assert run({"README.md": "Use /odd-claude:status.\n"}).returncode == 1
    assert run({"support/a.md": "See /odd-claude:work-unit-commits.\n"}).returncode == 1


def test_plugin_namespaced_mcp_tool_name_fails():
    """plugin-namespaced MCP tool name fails in shipped content"""
    r = run({"agents/a.md": "tools: mcp__plugin_odd-claude_review__review_status\n"})
    assert r.returncode == 1
    assert re.search(r"plugin-namespaced MCP tool name", r.stderr)


def test_global_names_pass_attributed_reference_allowed_runtime_dirs_not_scoped():
    """global names pass, an attributed reference is allowed, and runtime dirs are not scoped"""
    assert run({"skills/a.md": "Use odd-worker, /odd-status and mcp__odd-review__review_status. odd-claude: plain prose.\n"}).returncode == 0
    assert run({"skills/a.md": "legacy odd-claude:delta <!-- odd-check: allow -->\n"}).returncode == 0
    assert run({"src/a.py": "w = 'odd-claude:odd-worker'\n"}).returncode == 0


def test_forbidden_pattern_in_workflows_file_is_reported():
    """a forbidden pattern in a workflows/ file is reported"""
    r = run({"workflows/a.js": f"const x = '{G}-foo';\n"})
    assert r.returncode == 1
    assert re.search(r"workflows/a\.js:1: .* identifier", r.stderr)
    assert run({"workflows/a.js": "const x = 1;\n"}).returncode == 0
