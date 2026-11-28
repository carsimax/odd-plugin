"""Port of v9 installer/extras.spec.ts (runner injected)."""
import json
import os

import pytest

from odd_claude.installer.extras import DEFAULT_EXTRAS, ExtrasOptions, apply_extras, plan_extras, remove_extras
from odd_claude.installer.managed_settings import ManagedPaths
from odd_claude.installer.mcp import RunResult

LIST = json.dumps([{"id": "a@builtin", "scope": "user", "enabled": True}, {"id": "b@builtin", "scope": "user", "enabled": True}, {"id": "cc-plugin-sec-default@builtin", "scope": "managed", "enabled": True}])
runner = lambda c, a, env=None: RunResult(0, LIST, "")
failing = lambda c, a, env=None: RunResult(1, "", "no auth")
ROOT = "/h/.odd-claude/current"


@pytest.fixture
def sb(tmp_path):
    settings = str(tmp_path / "settings.json")

    class S:
        paths = ManagedPaths(settings, str(tmp_path / "odd" / "settings-state.json"), str(tmp_path / "odd" / "backups"))

        def init(self, obj):
            with open(settings, "w") as f:
                json.dump(obj, f)

        def read(self):
            with open(settings) as f:
                return json.load(f)

    return S()


def opts(status_line=True, connectors=True, skills=True, plugins=True, builtin=None):
    return ExtrasOptions(status_line, {"connectors": connectors, "skills": skills, "plugins": plugins}, builtin or {"mode": "all"})


def test_defaults_status_line_on_all_claude_ai_syncs_disabled_builtin_all():
    assert DEFAULT_EXTRAS == opts()


def test_apply_writes_statusline_claude_ai_keys_and_builtin_disables_remove_restores_previous(sb):
    sb.init({"theme": "dark", "statusLine": {"type": "command", "command": "mine"}, "syncClaudeAiSkills": True, "enabledPlugins": {"a@builtin": True, "user@mkt": True}})
    r = apply_extras(sb.paths, ROOT, DEFAULT_EXTRAS, runner)
    assert r.settings.status == "applied"
    assert r.warnings == []
    cur = sb.read()
    assert cur == {
        "theme": "dark", "statusLine": {"type": "command", "command": f'bash "{ROOT}/statusline/statusline.sh"'}, "syncClaudeAiSkills": False,
        "disableClaudeAiConnectors": True, "syncClaudeAiPlugins": False, "enabledPlugins": {"a@builtin": False, "user@mkt": True, "b@builtin": False},
    }
    assert list(cur) == ["theme", "statusLine", "syncClaudeAiSkills", "enabledPlugins", "disableClaudeAiConnectors", "syncClaudeAiPlugins"]
    assert list(cur["enabledPlugins"]) == ["a@builtin", "user@mkt", "b@builtin"]
    rm = remove_extras(sb.paths)
    assert rm.status == "applied"
    assert sb.read() == {"theme": "dark", "statusLine": {"type": "command", "command": "mine"}, "syncClaudeAiSkills": True, "enabledPlugins": {"a@builtin": True, "user@mkt": True}}


def test_remove_leaves_the_output_style_path_alone(sb):
    sb.init({"outputStyle": "odd"})
    apply_extras(sb.paths, ROOT, opts(builtin={"mode": "keep"}), runner)
    remove_extras(sb.paths)
    assert sb.read() == {"outputStyle": "odd"}


def test_discovery_failure_skips_the_builtin_step_with_a_warning_and_still_applies_the_rest(sb):
    sb.init({})
    r = apply_extras(sb.paths, ROOT, DEFAULT_EXTRAS, failing)
    assert r.warnings == ["builtin plugins skipped: claude plugin list failed: no auth"]
    assert "enabledPlugins" not in sb.read()
    assert sb.read()["statusLine"]["type"] == "command"


def test_options_turn_each_piece_off_subset_with_unknown_id_warns(sb):
    sb.init({})
    r = apply_extras(sb.paths, ROOT, opts(status_line=False, connectors=False, plugins=False, builtin={"mode": "subset", "ids": ["b@builtin", "zzz@builtin"]}), runner)
    assert sb.read() == {"syncClaudeAiSkills": False, "enabledPlugins": {"b@builtin": False}}
    assert r.warnings == ["unknown builtin plugin ids ignored: zzz@builtin"]


def test_plan_extras_lists_changes_without_writing(sb):
    sb.init({"a": 1})
    p = plan_extras(ROOT, DEFAULT_EXTRAS, runner)
    assert [".".join(c["path"]) for c in p.changes] == ["statusLine", "disableClaudeAiConnectors", "syncClaudeAiSkills", "syncClaudeAiPlugins", "enabledPlugins.a@builtin", "enabledPlugins.b@builtin"]
    assert p.builtin["ok"] and len(p.builtin["plugins"]) == 3
    assert sb.read() == {"a": 1}


def test_discovery_is_not_run_when_builtin_mode_is_keep():
    calls = []
    p = plan_extras(ROOT, opts(builtin={"mode": "keep"}), lambda c, a, env=None: calls.append(a) or RunResult(0, "[]", ""))
    assert calls == []
    assert p.builtin is None


def test_reinstalling_with_an_extra_turned_off_restores_the_value_odd_owned(sb):
    sb.init({"statusLine": {"type": "command", "command": "mine"}})
    apply_extras(sb.paths, ROOT, DEFAULT_EXTRAS, runner)
    apply_extras(sb.paths, ROOT, opts(status_line=False, connectors=False), runner)
    cur = sb.read()
    assert cur["statusLine"] == {"type": "command", "command": "mine"}
    assert "disableClaudeAiConnectors" not in cur
    assert cur["syncClaudeAiSkills"] is False
    assert cur["enabledPlugins"] == {"a@builtin": False, "b@builtin": False}


def test_a_builtin_subset_that_shrinks_restores_the_plugins_it_no_longer_disables_a_failed_discovery_keeps_them(sb):
    sb.init({})
    apply_extras(sb.paths, ROOT, DEFAULT_EXTRAS, runner)
    sub = opts(builtin={"mode": "subset", "ids": ["a@builtin"]})
    apply_extras(sb.paths, ROOT, sub, failing)
    assert sb.read()["enabledPlugins"] == {"a@builtin": False, "b@builtin": False}
    apply_extras(sb.paths, ROOT, sub, runner)
    assert sb.read()["enabledPlugins"] == {"a@builtin": False}


def test_nothing_to_apply_and_nothing_stale_leaves_the_file_alone(sb):
    r = apply_extras(sb.paths, ROOT, opts(status_line=False, connectors=False, skills=False, plugins=False, builtin={"mode": "keep"}), runner)
    assert r.settings is None and r.changes == []
    assert not os.path.exists(sb.paths.settings_path)
