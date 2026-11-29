"""Port of v9 installer/hooks-config.spec.ts. The command shape is the intended v10 difference: `"<oddRoot>/venv/bin/python" -m odd_claude.hooks.run <Event>`."""
import copy
import json
import os
from types import SimpleNamespace

import pytest

from odd_claude.installer.hooks_config import HooksOpts, build_hook_entries, install_hooks, merge_hooks, uninstall_hooks, unmerge_hooks

HOOKS_JSON = {"hooks": {
    "SessionStart": [{"hooks": [{"type": "command", "command": 'node "${CLAUDE_PLUGIN_ROOT}/dist/hooks/run.js" SessionStart'}]}],
    "PreToolUse": [{"matcher": "Bash|Edit|Write|NotebookEdit|Read|Grep|Glob|Agent|Task", "hooks": [{"type": "command", "command": 'node "${CLAUDE_PLUGIN_ROOT}/dist/hooks/run.js" PreToolUse', "timeout": 30}]}],
    "PostToolUse": [{"matcher": "Read|Grep|mcp__codegraph__.*|mcp__plugin_odd-claude_codegraph__.*", "hooks": [{"type": "command", "command": 'node "${CLAUDE_PLUGIN_ROOT}/dist/hooks/run.js" PostToolUse', "timeout": 5}]}],
    "SubagentStart": [{"hooks": [{"type": "command", "command": 'node "${CLAUDE_PLUGIN_ROOT}/dist/hooks/run.js" SubagentStart', "timeout": 5, "async": True}]}],
}}
FOREIGN = {"hooks": [{"type": "command", "command": "foreign.sh"}]}


@pytest.fixture
def sb(tmp_path):
    odd_root = str(tmp_path / "odd" / "current")
    os.makedirs(os.path.join(odd_root, "hooks"))
    with open(os.path.join(odd_root, "hooks", "hooks.json"), "w") as f:
        json.dump(HOOKS_JSON, f)
    settings = str(tmp_path / "settings.json")
    odd_home = str(tmp_path / "odd")

    def init(obj):
        with open(settings, "w") as f:
            f.write(json.dumps(obj, indent=2) + "\n")

    def read():
        with open(settings) as f:
            return json.load(f)

    return SimpleNamespace(odd_root=odd_root, settings=settings, backup_dir=str(tmp_path / "odd" / "backups"), odd_home=odd_home, init=init, read=read,
                           opts=HooksOpts(settings_path=settings, backup_dir=str(tmp_path / "odd" / "backups"), odd_root=odd_root, odd_home=odd_home, default_odd_home=odd_home))


def entries_for(sb):
    return build_hook_entries(sb.odd_root, sb.odd_home, sb.odd_home)


def test_build_hook_entries_mirrors_events_matchers_timeouts_and_async(sb):
    e = entries_for(sb)
    assert list(e) == ["SessionStart", "PreToolUse", "PostToolUse", "SubagentStart"]
    run = f'"{sb.odd_root}/venv/bin/python" -m odd_claude.hooks.run'
    assert e["SessionStart"] == [{"hooks": [{"type": "command", "command": f"{run} SessionStart"}]}]
    assert e["PreToolUse"] == [{"matcher": "Bash|Edit|Write|NotebookEdit|Read|Grep|Glob|Agent|Task", "hooks": [{"type": "command", "command": f"{run} PreToolUse", "timeout": 30}]}]
    assert e["SubagentStart"][0]["hooks"][0] == {"type": "command", "command": f"{run} SubagentStart", "timeout": 5, "async": True}
    assert "node" not in e["SessionStart"][0]["hooks"][0]["command"]


def test_build_hook_entries_drops_the_plugin_namespaced_codegraph_matcher(sb):
    assert entries_for(sb)["PostToolUse"][0]["matcher"] == "Read|Grep|mcp__codegraph__.*"


def test_build_hook_entries_prefixes_odd_claude_home_only_for_a_non_default_home(sb):
    e = build_hook_entries(sb.odd_root, "/custom/home", sb.odd_home)
    assert e["SessionStart"][0]["hooks"][0]["command"] == f'ODD_CLAUDE_HOME="/custom/home" "{sb.odd_root}/venv/bin/python" -m odd_claude.hooks.run SessionStart'


def test_merge_hooks_is_idempotent_and_keeps_foreign_hooks_in_order(sb):
    entries = entries_for(sb)
    before = {"theme": "x", "hooks": {"SessionStart": [FOREIGN], "Notification": [FOREIGN]}}
    snapshot = copy.deepcopy(before)
    once = merge_hooks(before, entries)
    assert once["hooks"]["SessionStart"][0] == FOREIGN
    assert len(once["hooks"]["SessionStart"]) == 2
    assert once["hooks"]["Notification"] == [FOREIGN]
    assert list(once["hooks"])[:2] == ["SessionStart", "Notification"]
    assert once["theme"] == "x"
    assert merge_hooks(once, entries) == once
    assert before == snapshot, "input is not mutated"


def test_merge_hooks_refreshes_our_entry_in_place_when_its_definition_changed(sb):
    once = merge_hooks({"hooks": {"PreToolUse": [FOREIGN]}}, entries_for(sb))
    entries = entries_for(sb)
    entries["PreToolUse"][0]["hooks"][0]["timeout"] = 99
    twice = merge_hooks(once, entries)
    assert len(twice["hooks"]["PreToolUse"]) == 2
    assert twice["hooks"]["PreToolUse"][1]["hooks"][0]["timeout"] == 99


def test_unmerge_hooks_removes_exactly_ours_keeps_foreign_even_in_a_shared_group_and_drops_empties(sb):
    entries = entries_for(sb)
    mixed = {"hooks": {"SessionStart": [{"hooks": [FOREIGN["hooks"][0], entries["SessionStart"][0]["hooks"][0]]}], "PreToolUse": [FOREIGN]}}
    out = unmerge_hooks(merge_hooks(mixed, entries), sb.odd_root)
    assert out == {"hooks": {"SessionStart": [FOREIGN], "PreToolUse": [FOREIGN]}}
    assert unmerge_hooks(merge_hooks({"a": 1}, entries), sb.odd_root) == {"a": 1}


def test_install_backs_up_writes_atomically_and_is_idempotent_uninstall_restores_foreign(sb):
    sb.init({"theme": "x", "hooks": {"Stop": [FOREIGN]}})
    assert install_hooks(sb.opts).status == "applied"
    assert len(os.listdir(sb.backup_dir)) == 1
    with open(sb.settings) as f:
        after = f.read()
    assert after.endswith("\n")
    assert install_hooks(sb.opts).status == "unchanged"
    with open(sb.settings) as f:
        assert f.read() == after
    assert uninstall_hooks(sb.opts).status == "applied"
    assert sb.read() == {"theme": "x", "hooks": {"Stop": [FOREIGN]}}
    assert uninstall_hooks(sb.opts).status == "unchanged"


def test_install_refuses_invalid_settings_json_and_uninstall_without_a_file_is_a_noop(sb):
    assert uninstall_hooks(sb.opts).status == "unchanged"
    with open(sb.settings, "w") as f:
        f.write("{oops")
    assert install_hooks(sb.opts).status == "error"
    with open(sb.settings) as f:
        assert f.read() == "{oops"


def test_install_drops_odd_events_a_newer_hooks_json_no_longer_ships_and_keeps_foreign(sb):
    sb.init({"hooks": {"SubagentStart": [FOREIGN]}})
    install_hooks(sb.opts)
    assert len(sb.read()["hooks"]["SubagentStart"]) == 2
    rest = {k: v for k, v in HOOKS_JSON["hooks"].items() if k != "SubagentStart"}
    with open(os.path.join(sb.odd_root, "hooks", "hooks.json"), "w") as f:
        json.dump({"hooks": rest}, f)
    install_hooks(sb.opts)
    assert sb.read()["hooks"]["SubagentStart"] == [FOREIGN]
    assert sb.read()["hooks"]["SessionStart"]


V9_CMD = 'node "{root}/dist/hooks/run.js" {event}'


def test_removal_recognises_the_v9_node_shape_and_the_v10_python_shape(sb):
    root = sb.odd_root
    v9 = {"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": V9_CMD.format(root=root, event="SessionStart")}]}, FOREIGN],
                    "Stop": [{"hooks": [{"type": "command", "command": f'ODD_CLAUDE_HOME="/x" ' + V9_CMD.format(root=root, event="Stop")}]}]}}
    assert unmerge_hooks(v9, root) == {"hooks": {"SessionStart": [FOREIGN]}}
    v10 = merge_hooks({"hooks": {"SessionStart": [FOREIGN]}}, build_hook_entries(root, "/x", sb.odd_home))
    assert unmerge_hooks(v10, root) == {"hooks": {"SessionStart": [FOREIGN]}}
    # another install root is never ours
    assert unmerge_hooks(v10, "/elsewhere/current") == v10


def test_install_over_a_v9_install_replaces_the_node_entries_and_uninstall_leaves_foreign(sb):
    v9 = {"hooks": {"SessionStart": [FOREIGN, {"hooks": [{"type": "command", "command": V9_CMD.format(root=sb.odd_root, event="SessionStart")}]}]}}
    sb.init(v9)
    assert install_hooks(sb.opts).status == "applied"
    cmds = [h["command"] for g in sb.read()["hooks"]["SessionStart"] for h in g["hooks"]]
    assert cmds == ["foreign.sh", f'"{sb.odd_root}/venv/bin/python" -m odd_claude.hooks.run SessionStart']
    uninstall_hooks(sb.opts)
    assert sb.read() == {"hooks": {"SessionStart": [FOREIGN]}}


def test_shape_v9_builds_the_v9_node_command_and_install_rewrites_v10_entries_back(sb):
    e9 = build_hook_entries(sb.odd_root, sb.odd_home, sb.odd_home, shape="v9")
    assert e9["SessionStart"][0]["hooks"][0]["command"] == f'node "{sb.odd_root}/dist/hooks/run.js" SessionStart'
    assert build_hook_entries(sb.odd_root, "/c", sb.odd_home, shape="v9")["SessionStart"][0]["hooks"][0]["command"] == f'ODD_CLAUDE_HOME="/c" node "{sb.odd_root}/dist/hooks/run.js" SessionStart'
    sb.init({"hooks": {"SessionStart": [FOREIGN]}})
    install_hooks(sb.opts)
    v9opts = HooksOpts(sb.settings, sb.backup_dir, sb.odd_root, sb.odd_home, sb.odd_home, shape="v9")
    assert install_hooks(v9opts).status == "applied"
    cmds = [h["command"] for g in sb.read()["hooks"]["SessionStart"] for h in g["hooks"]]
    assert cmds == ["foreign.sh", f'node "{sb.odd_root}/dist/hooks/run.js" SessionStart']
    assert install_hooks(v9opts).status == "unchanged"
    assert uninstall_hooks(v9opts).status == "applied"
    assert sb.read() == {"hooks": {"SessionStart": [FOREIGN]}}
