"""Differential: the settings-layer modules run through the compiled v9 `dist/installer/*.js` and through Python on the same inputs.
Only the intended command shapes are masked (the hook run command and the odd-review argv tail); nothing else is. Sandboxed under tmp_path."""
import json
import os

import pytest

from lib.v9_oracle import DIST, needs_v9, v9
from odd_claude.installer.builtin_plugins import builtin_plugin_changes
from odd_claude.installer.claude_ai import claude_ai_changes
from odd_claude.installer.deps import plan_deps
from odd_claude.installer.hooks_config import build_hook_entries, merge_hooks, unmerge_hooks
from odd_claude.installer.managed_settings import ManagedPaths, apply_managed_settings, restore_managed_settings
from odd_claude.installer.statusline import statusline_changes

pytestmark = [needs_v9, pytest.mark.skipif(not (DIST / "installer" / "managed-settings.js").is_file(), reason="v9 dist/installer missing")]

INST = "installer/"


def test_claude_ai_changes_equal_v9():
    for o in ({"connectors": a, "skills": b, "plugins": c} for a in (True, False) for b in (True, False) for c in (True, False)):
        assert claude_ai_changes(o) == v9(INST + "claude-ai", "claudeAiChanges", o)


def test_statusline_changes_equal_v9():
    for root in ("/h/.odd-claude/current", "/h/.odd-claude/current//", "/a b/c"):
        assert statusline_changes(root) == v9(INST + "statusline", "statusLineChanges", root)


PLUGINS = [
    {"id": "a@builtin", "scope": "user", "enabled": True, "protected": False},
    {"id": "cc-plugin-sec-default@builtin", "scope": "managed", "enabled": True, "protected": True},
    {"id": "b@builtin", "protected": False},
]


@pytest.mark.parametrize("sel", [{"mode": "all"}, {"mode": "keep"}, {"mode": "subset", "ids": ["b@builtin", "nope", "cc-plugin-sec-default@builtin", "b@builtin"]}, {"mode": "subset", "ids": []}])
def test_builtin_plugin_changes_equal_v9(sel):
    py = builtin_plugin_changes(PLUGINS, sel)
    assert {"changes": py.changes, "unknown": py.unknown, "protectedSkipped": py.protected_skipped} == v9(INST + "builtin-plugins", "builtinPluginChanges", PLUGINS, sel)


@pytest.mark.parametrize("engram,codegraph,brew,npm", [(a, b, c, e) for a in (True, False) for b in (True, False) for c in (True, False) for e in (True, False)])
def test_plan_deps_equal_v9_for_engram_and_codegraph(engram, codegraph, brew, npm):
    js = v9(INST + "deps", "planDeps", {"engram": engram, "codegraph": codegraph, "brew": brew, "npm": npm})
    py = plan_deps({"engram": engram, "codegraph": codegraph, "brew": brew, "npm": npm, "uv": True, "gh": True})
    assert py == js  # uv and gh only add entries when missing, the intended difference


# ---- hooks -------------------------------------------------------------------------------------------------------------

HOOKS_JSON = {"hooks": {
    "SessionStart": [{"hooks": [{"type": "command", "command": "x"}]}],
    "PreToolUse": [{"matcher": "Bash|Edit", "hooks": [{"type": "command", "command": "x", "timeout": 30}]}],
    "PostToolUse": [{"matcher": "Read|mcp__codegraph__.*|mcp__plugin_odd-claude_codegraph__.*", "hooks": [{"type": "command", "command": "x", "timeout": 5}]}],
    "SubagentStart": [{"hooks": [{"type": "command", "command": "x", "timeout": 5, "async": True}]}],
}}
FOREIGN = {"hooks": [{"type": "command", "command": "foreign.sh"}]}
JS_RUN = 'node "{root}/dist/hooks/run.js" {event}'
PY_RUN = '"{root}/venv/bin/python" -m odd_claude.hooks.run {event}'


def mask(obj, root, shape):
    """Replaces exactly the run command of the given shape by a placeholder."""
    s = json.dumps(obj)
    for ev in HOOKS_JSON["hooks"]:
        s = s.replace(json.dumps(shape.format(root=root, event=ev))[1:-1], f"<RUN {ev}>")
    return json.loads(s)


@pytest.fixture
def odd_root(tmp_path):
    root = tmp_path / "odd" / "current"
    (root / "hooks").mkdir(parents=True)
    (root / "hooks" / "hooks.json").write_text(json.dumps(HOOKS_JSON))
    return str(root)


@pytest.mark.parametrize("home", ["default", "/custom/home"])
def test_build_hook_entries_equal_v9_modulo_the_command_shape(odd_root, home):
    default = os.path.dirname(odd_root)
    odd_home = default if home == "default" else home
    py = build_hook_entries(odd_root, odd_home, default)
    js = v9(INST + "hooks-config", "buildHookEntries", {"oddRoot": odd_root, "oddHome": odd_home, "defaultOddHome": default})
    assert mask(py, odd_root, PY_RUN) == mask(js, odd_root, JS_RUN)
    assert list(py) == list(js)


SETTINGS = [
    {},
    {"theme": "x", "hooks": {"SessionStart": [FOREIGN], "Notification": [FOREIGN]}},
    {"hooks": {"SessionStart": [{"hooks": [FOREIGN["hooks"][0], {"type": "command", "command": "OURS SessionStart"}]}], "Stop": "oops"}},
    {"hooks": [1, 2], "a": 1},
    {"hooks": {"SubagentStart": [FOREIGN, {"hooks": "bad"}, 7]}},
]


@pytest.mark.parametrize("settings", SETTINGS)
def test_merge_and_unmerge_equal_v9_on_v9_shaped_entries(odd_root, settings):
    default = os.path.dirname(odd_root)
    entries = v9(INST + "hooks-config", "buildHookEntries", {"oddRoot": odd_root, "oddHome": default, "defaultOddHome": default})
    assert merge_hooks(settings, entries) == v9(INST + "hooks-config", "mergeHooks", settings, entries)
    merged = merge_hooks(settings, entries)
    assert unmerge_hooks(merged, odd_root) == v9(INST + "hooks-config", "unmergeHooks", merged, odd_root)
    assert unmerge_hooks(settings, odd_root) == v9(INST + "hooks-config", "unmergeHooks", settings, odd_root)


@pytest.mark.parametrize("settings", SETTINGS[:2] + SETTINGS[4:])
def test_merge_and_unmerge_with_python_entries_equal_v9_modulo_the_command_shape(odd_root, settings):
    default = os.path.dirname(odd_root)
    py_entries = build_hook_entries(odd_root, default, default)
    js_entries = v9(INST + "hooks-config", "buildHookEntries", {"oddRoot": odd_root, "oddHome": default, "defaultOddHome": default})
    py = merge_hooks(settings, py_entries)
    js = v9(INST + "hooks-config", "mergeHooks", settings, js_entries)
    assert mask(py, odd_root, PY_RUN) == mask(js, odd_root, JS_RUN)
    assert unmerge_hooks(py, odd_root) == v9(INST + "hooks-config", "unmergeHooks", js, odd_root)


# ---- managed settings (file effects) -------------------------------------------------------------------------------------


def c(path, value):
    return {"path": path, "value": value}


SEEDS = {
    "plain": '{"theme":"dark","env":{"A":"1"}}',
    "absent": None,
    "blank": "  \n",
    "not-object": "[1,2]",
    "number-formats": '{"n":1.50,"big":12345678901234567890,"u":"\\u00e9\\u2028","e":1e21,"neg":-0}',
    "intermediate": '{"enabledPlugins":"oops"}',
    "owned": '{"outputStyle":"concise","enabledPlugins":{"a@builtin":true,"u@m":true}}',
    "dangling": "<dangling>",
}
OPS = [
    ("apply", [c(["outputStyle"], "odd"), c(["enabledPlugins", "x@builtin"], False)]),
    ("apply", [c(["outputStyle"], "odd")]),
    ("apply", [c(["outputStyle"], "odd2"), c(["statusLine"], {"type": "command", "command": "x"}), c(["enabledPlugins", "a@builtin"], False)]),
    ("restore", ["only", [["outputStyle"]]]),
    ("restore", None),
    ("restore", None),
]


def run_py(tmp, seed, ops):
    out = []
    p = ManagedPaths(str(tmp / "settings.json"), str(tmp / "odd" / "settings-state.json"), str(tmp / "odd" / "backups"))
    for kind, arg in ops:
        if kind == "apply":
            r = apply_managed_settings(p, arg)
            out.append({"status": r.status, "changed": r.changed, "error": r.error, "backup": bool(r.backup_path)})
        else:
            r = restore_managed_settings(p, arg[1] if arg else None)
            out.append({"status": r.status, "restored": r.restored, "kept": r.kept, "error": r.error, "backup": bool(r.backup_path)})
    return out


def run_js(tmp, seed, ops):
    out = []
    p = {"settingsPath": str(tmp / "settings.json"), "statePath": str(tmp / "odd" / "settings-state.json"), "backupDir": str(tmp / "odd" / "backups")}
    for kind, arg in ops:
        r = v9(INST + "managed-settings", "applyManagedSettings", p, arg) if kind == "apply" else v9(INST + "managed-settings", "restoreManagedSettings", p, *([arg[1]] if arg else []))
        out.append({"status": r["status"], "error": r.get("error"), "backup": bool(r.get("backupPath")), **{k: r[k] for k in ("changed", "restored", "kept") if k in r}})
    return out


def snapshot(tmp):
    def rd(p):
        return open(p).read() if os.path.exists(p) else None

    bdir = tmp / "odd" / "backups"
    backups = sorted(open(bdir / n).read() for n in os.listdir(bdir)) if bdir.exists() else []
    return {"settings": rd(tmp / "settings.json") if not os.path.islink(tmp / "settings.json") else "<link>", "state": rd(tmp / "odd" / "settings-state.json"), "backups": backups}


@pytest.mark.parametrize("name", list(SEEDS))
def test_apply_and_restore_equal_v9_on_twin_sandboxes(tmp_path, name):
    seed = SEEDS[name]
    dirs = []
    for tag in ("py", "js"):
        d = tmp_path / tag
        d.mkdir()
        if seed == "<dangling>":
            os.symlink(str(d / "missing.json"), d / "settings.json")
        elif seed is not None:
            (d / "settings.json").write_text(seed)
        dirs.append(d)
    py, js = (run_py(dirs[0], seed, OPS), run_js(dirs[1], seed, OPS))

    def norm(x, d):
        return json.loads(json.dumps(x).replace(str(d), "<D>"))

    assert norm(py, dirs[0]) == norm(js, dirs[1])
    assert norm(snapshot(dirs[0]), dirs[0]) == norm(snapshot(dirs[1]), dirs[1])


@pytest.mark.parametrize("home", ["default", "/custom/home"])
def test_build_hook_entries_shape_v9_equals_v9_with_no_masking(odd_root, home):
    default = os.path.dirname(odd_root)
    odd_home = default if home == "default" else home
    js = v9(INST + "hooks-config", "buildHookEntries", {"oddRoot": odd_root, "oddHome": odd_home, "defaultOddHome": default})
    assert build_hook_entries(odd_root, odd_home, default, shape="v9") == js
