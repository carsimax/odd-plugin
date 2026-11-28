"""Differential: the pure installer front-end functions (args parsing, selection, extras, flow context) against the compiled v9 modules on the same inputs."""
import dataclasses

import pytest

from lib.v9_oracle import DIST, needs_v9, v9_many
from odd_claude.installer.args import extras_from_args, parse_args, selection_from_args
from odd_claude.installer.orchestrate import flow_context

pytestmark = [needs_v9, pytest.mark.skipif(not (DIST / "installer" / "args.js").is_file() or not (DIST / "installer" / "orchestrate.js").is_file(), reason="v9 dist/installer missing")]

ARGVS = [
    [], ["install"], ["reapply"], ["--help"], ["-h"], ["--version"], ["install", "--bogus"], ["frobnicate"], ["install", "update"], ["install", "--source"], ["install", "--source", "--yes"],
    ["install", "--dry-run=1"], ["install", "--source=/x", "--profile=max", "--model=worker=haiku"], ["install", "--model", "worker=opus", "--model", "odd-explore=sonnet", "--disable-builtin", "a", "--disable-builtin", "b"],
    ["install", "--no-deps", "--no-statusline", "--keep-claude-ai-connectors", "--keep-claude-ai-skills", "--keep-claude-ai-plugins", "--keep-builtin-plugins", "--yes", "--force", "--json", "--dry-run", "--purge"],
    ["rollback", "--to", "1.2.3"], ["backups", "--restore", "id"], ["uninstall", "--purge", "-h"], ["--"], ["--=x"], ["-x"], ["install", "--to"], ["install", "--to", "-h"], ["models", "--profile", "economy"],
    ["install", "--profile", ""], ["install", "--source="], ["status", "--json", "--bogus=1"],
]


def camel(a):
    names = {"dry_run": "dryRun", "status_line": "statusLine", "claude_ai": "claudeAi", "keep_builtin": "keepBuiltin", "disable_builtin": "disableBuiltin"}
    return {names.get(k, k): v for k, v in dataclasses.asdict(a).items() if v is not None}


def test_parse_args_matches_v9():
    exp = v9_many("installer/args", "parseArgs", [[a] for a in ARGVS])
    for argv, e in zip(ARGVS, exp):
        r = parse_args(argv)
        got = {"ok": True, "args": camel(r.args)} if r.ok else {"ok": False, "error": r.error}
        assert got == e, argv


def test_selection_and_extras_from_args_match_v9():
    parsed = v9_many("installer/args", "parseArgs", [[a] for a in ARGVS])
    ok_cases = [(argv, e["args"]) for argv, e in zip(ARGVS, parsed) if e["ok"]]
    sel = v9_many("installer/args", "selectionFromArgs", [[a] for _, a in ok_cases])
    ext = v9_many("installer/args", "extrasFromArgs", [[a] for _, a in ok_cases])
    for (argv, _), s, x in zip(ok_cases, sel, ext):
        args = parse_args(argv).args
        try:
            got = selection_from_args(args)
        except ValueError as err:
            got = {"__error__": str(err)}
        assert got == s, argv
        e = extras_from_args(args)
        assert {"statusLine": e.status_line, "claudeAi": e.claude_ai, "builtin": e.builtin} == {k: x[k] for k in ("statusLine", "claudeAi", "builtin")}, argv


ENVS = [{}, {"CLAUDE_CONFIG_DIR": "/c"}, {"ODD_CLAUDE_HOME": "/o"}, {"ODD_CLAUDE_HOME": "/o", "ODD_CLAUDE_DATA": "/d"}, {"CLAUDE_CONFIG_DIR": "", "ODD_CLAUDE_HOME": ""}]


def test_flow_context_matches_v9():
    exp = v9_many("installer/orchestrate", "flowContext", [[{"env": e, "homedir": "/h"}] for e in ENVS])
    for env, e in zip(ENVS, exp):
        c = flow_context(env, "/h")
        assert {"oddRoot": c.odd_root, "defaultOddHome": c.default_odd_home, "settingsPath": c.managed.settings_path, "statePath": c.managed.state_path, "backupDir": c.managed.backup_dir,
                "claudeDir": c.paths.claude_dir, "dataDir": c.paths.data_dir, "oddHome": c.paths.odd_home} == {
            "oddRoot": e["oddRoot"], "defaultOddHome": e["defaultOddHome"], "settingsPath": e["managed"]["settingsPath"], "statePath": e["managed"]["statePath"], "backupDir": e["managed"]["backupDir"],
            "claudeDir": e["paths"]["claudeDir"], "dataDir": e["paths"]["dataDir"], "oddHome": e["paths"]["oddHome"]}, env


def test_plugin_state_helpers_match_v9(tmp_path):
    import os

    from odd_claude.installer.plugin_migration import migrate_plugin_state, plugin_data_dir

    for n in ("odd-claude-b", "odd-claude-a", "other"):
        os.makedirs(tmp_path / "plugins" / "data" / n)
    assert plugin_data_dir(str(tmp_path)) == v9_many("installer/plugin-migration", "pluginDataDir", [[str(tmp_path)]])[0]
    src, dst = tmp_path / "s", tmp_path / "d"
    src.mkdir()
    dst.mkdir()
    for n in ("profiles.json", "persona.json", "x.json"):
        (src / n).write_text(n)
    (dst / "persona.json").write_text("keep")
    v9_dst = tmp_path / "d9"
    v9_dst.mkdir()
    (v9_dst / "persona.json").write_text("keep")
    assert migrate_plugin_state(str(src), str(dst)) == v9_many("installer/plugin-migration", "migratePluginState", [[str(src), str(v9_dst)]])[0]
    assert sorted(os.listdir(dst)) == sorted(os.listdir(v9_dst))
