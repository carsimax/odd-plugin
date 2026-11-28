"""S4: applying then removing hooks, MCP, managed settings and extras keeps every unrelated settings.json entry equal in value and order. Sandboxed under tmp_path."""
import json
import os

from odd_claude.installer.extras import DEFAULT_EXTRAS, apply_extras, remove_extras
from odd_claude.installer.hooks_config import HooksOpts, install_hooks, uninstall_hooks
from odd_claude.installer.managed_settings import ManagedPaths, install_output_style, uninstall_output_style
from odd_claude.installer.mcp import RunResult, apply_mcp, remove_mcp

FOREIGN_HOOK = {"matcher": "Bash", "hooks": [{"type": "command", "command": "/usr/local/bin/audit.sh", "timeout": 10}]}
USER = {
    "model": "opus",
    "permissions": {"allow": ["Bash(git status)", "Read(~/notes/**)"], "deny": ["Bash(rm -rf:*)"], "defaultMode": "acceptEdits"},
    "env": {"B": "2", "A": "1"},
    "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "notify.sh"}]}], "SessionStart": [FOREIGN_HOOK], "Notification": [FOREIGN_HOOK]},
    "mcpServers": {"mine": {"command": "my-mcp", "args": ["--x"]}, "another": {"url": "http://localhost:1"}},
    "enabledPlugins": {"zeta@mkt": True, "alpha@builtin": True},
    "zzz": [3, 1, 2],
    "aaa": None,
}
LIST = json.dumps([{"id": "alpha@builtin", "scope": "user", "enabled": True}, {"id": "beta@builtin", "scope": "user", "enabled": True}])


def test_unrelated_entries_survive_apply_then_remove_in_value_and_order(tmp_path):
    settings = tmp_path / "home" / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True)
    original = json.dumps(USER, indent=2) + "\n"
    settings.write_text(original)
    odd_home = tmp_path / "home" / ".odd-claude"
    odd_root = odd_home / "current"
    (odd_root / "hooks").mkdir(parents=True)
    (odd_root / "hooks" / "hooks.json").write_text(json.dumps({"hooks": {
        "SessionStart": [{"hooks": [{"type": "command", "command": "x"}]}], "Stop": [{"hooks": [{"type": "command", "command": "x", "timeout": 5}]}], "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "x"}]}]}}))
    state = str(odd_home / "settings-state.json")
    paths = ManagedPaths(str(settings), state, str(odd_home / "backups"))
    hooks = HooksOpts(str(settings), str(odd_home / "backups"), str(odd_root), str(odd_home), str(odd_home))
    registered = []

    def runner(cmd, args, env=None):
        if args[1] == "get":
            return RunResult(1, "", "No MCP server found with name: " + args[2])
        registered.append(args)
        return RunResult(0, "", "")

    assert install_output_style(paths).status == "applied"
    assert install_hooks(hooks).status == "applied"
    assert apply_extras(paths, str(odd_root), DEFAULT_EXTRAS, lambda c, a, env=None: RunResult(0, LIST, "")).settings.status == "applied"
    before_mcp = settings.read_text()
    assert [x["status"] for x in apply_mcp(runner, str(odd_root), state, data_dir=str(odd_home / "data"))["results"]] == ["added", "added"]
    assert settings.read_text() == before_mcp, "MCP registration goes through `claude`, never through settings.json"

    mid = json.loads(settings.read_text())
    assert mid["hooks"]["Notification"] == [FOREIGN_HOOK] and mid["hooks"]["SessionStart"][0] == FOREIGN_HOOK
    assert mid["outputStyle"] == "odd" and mid["enabledPlugins"] == {"zeta@mkt": True, "alpha@builtin": False, "beta@builtin": False}
    for k in USER:
        if k not in ("hooks", "enabledPlugins"):
            assert mid[k] == USER[k]

    assert [x["status"] for x in remove_mcp(runner, state)["results"]] == ["removed", "removed"]
    assert uninstall_hooks(hooks).status == "applied"
    assert remove_extras(paths).status == "applied"
    assert uninstall_output_style(paths).status == "applied"

    after = settings.read_text()
    assert after == original, "same values, same key order, same formatting"
    assert json.loads(after) == USER and list(json.loads(after)) == list(USER)
    assert list(json.loads(after)["hooks"]) == list(USER["hooks"])
    assert [a[4] for a in registered if a[1] == "remove"] == ["odd-review", "codegraph"]
    assert os.path.isdir(odd_home / "backups")


def test_removal_only_touches_what_still_matches_what_we_wrote(tmp_path):
    """A user edit made after install is kept, and unrelated entries are still intact."""
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps(USER, indent=2) + "\n")
    paths = ManagedPaths(str(settings), str(tmp_path / "odd" / "settings-state.json"), str(tmp_path / "odd" / "backups"))
    apply_extras(paths, "/r/current", DEFAULT_EXTRAS, lambda c, a, env=None: RunResult(0, LIST, ""))
    cur = json.loads(settings.read_text())
    cur["syncClaudeAiSkills"] = True  # the user flips one of our keys
    cur["extra"] = {"mine": 1}
    settings.write_text(json.dumps(cur, indent=2) + "\n")
    r = remove_extras(paths)
    assert [k["path"] for k in r.kept] == [["syncClaudeAiSkills"]]
    out = json.loads(settings.read_text())
    assert out["syncClaudeAiSkills"] is True and out["extra"] == {"mine": 1}
    assert {k: v for k, v in out.items() if k not in ("syncClaudeAiSkills", "extra")} == USER
