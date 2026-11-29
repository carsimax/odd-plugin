"""S7/S8: the READMEs describe v10 (heading, real subcommands, no node/npm instructions)."""
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ROOT_README = ROOT / "README.md"
PLUGIN_README = ROOT / "plugins" / "odd-claude" / "README.md"
# The S8 sections, identified by heading (level-2 sections run to the next level-2 heading).
S8_SECTIONS = {
    ROOT_README: ["Quick path"],
    PLUGIN_README: ["Requirements", "Install", "Installer", "Receipt-driven review (RDD)", "Commands", "Development"],
}


def section(text: str, heading: str) -> str:
    m = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert m, f"missing section {heading}"
    return m.group(1)


def help_subcommands() -> set[str]:
    out = subprocess.run([str(Path(sys.executable).parent / "odd-claude"), "--help"], capture_output=True, text=True, check=True, cwd=ROOT).stdout
    line = next(l for l in out.splitlines() if l.startswith("commands:"))
    return {w.strip() for w in line.removeprefix("commands:").split(",")}


def test_whats_new_10_0_0():
    assert re.search(r"^## What's new in 10\.0\.0$", PLUGIN_README.read_text(encoding="utf-8"), re.M)


def test_readme_commands_exist():
    known = help_subcommands()
    assert {"install", "update", "rollback", "uninstall", "reapply", "models", "backups", "mcp", "review-mode"} <= known
    for path, headings in S8_SECTIONS.items():
        text = path.read_text(encoding="utf-8")
        for heading in headings:
            body = section(text, heading)
            for word in re.findall(r"odd-claude ([a-z][a-z-]*)", body):
                assert word in known, f"{path.name} / {heading}: `odd-claude {word}` is not a subcommand"
            assert not re.search(r"\bnode |\bnpm ", body), f"{path.name} / {heading}: node/npm instruction"


def s8_bodies():
    for path, headings in S8_SECTIONS.items():
        text = path.read_text(encoding="utf-8")
        for heading in headings:
            yield path, heading, section(text, heading)


def test_s8_sections_name_no_dist_or_js_paths():
    for path, heading, body in s8_bodies():
        assert not re.search(r"\bdist/|\.m?js\b", body), f"{path.name} / {heading}: dist/ or .js/.mjs path"


def test_readme_no_terminal_exit_code_matches_the_real_exit():
    claimed = re.search(r"without a subcommand it prints the usage and exits (\d)", section(PLUGIN_README.read_text(encoding="utf-8"), "Installer"))
    assert claimed
    r = subprocess.run([str(Path(sys.executable).parent / "odd-claude")], stdin=subprocess.DEVNULL, capture_output=True, text=True, cwd=ROOT)
    # Two entry points, two behaviours: the console `odd-claude` (cli/main.py) exits 0 with usage on stdout, which the README describes;
    # the installer's own `python -m odd_claude.installer` (installer/cli.py) exits 2 with "Usage: odd-claude" on stderr (test below).
    assert r.returncode == int(claimed.group(1))
    assert r.stdout.startswith("usage: odd-claude <command> [args...]\ncommands: ")


def test_installer_own_entry_no_terminal_exits_2_with_usage_on_stderr(tmp_path):
    env = {**os.environ, "HOME": str(tmp_path), "CLAUDE_CONFIG_DIR": str(tmp_path / "claude"), "ODD_CLAUDE_HOME": str(tmp_path / "odd"), "ODD_CLAUDE_BIN_DIR": str(tmp_path / "bin")}
    r = subprocess.run([sys.executable, "-m", "odd_claude.installer"], stdin=subprocess.DEVNULL, capture_output=True, text=True, cwd=ROOT, env=env)
    assert r.returncode == 2
    assert r.stderr.startswith("Usage: odd-claude")
