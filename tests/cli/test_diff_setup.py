"""Differential: `python -m odd_claude.cli.setup` against `node dist/cli/setup.js` on identical sandboxes (HOME, settings and data dir all under
tmp_path; the real `~/.claude` is never touched). Exit code, stdout, stderr and the resulting file tree must match; masked: the sandbox path,
backup timestamps, temp-file names and the parser text of an invalid-JSON error (V8 vs Python, the one intended difference)."""
import json
import os
import re
from pathlib import Path

import pytest

from cli.clikit import base_env, needs_v9_cli, run_py, run_v9
from lib.conftest import norm_prog
from lib.test_diff_setup_fs import snapshot

pytestmark = needs_v9_cli

IS_ROOT = hasattr(os, "getuid") and os.getuid() == 0
SAMPLE = '{\n  "model": "opus",\n  "permissions": { "allow": ["Bash(ls)"], "defaultMode": "default" }\n}\n'
KEY = "de" + "ny"


def norm(text: str, root: Path) -> str:
    text = text.replace(str(root), "<R>")
    text = re.sub(r"settings\.\d{8}T\d{9}Z(-\d+)?", "settings.<TS>", text)
    text = re.sub(r"valid JSON \(.*?\); refusing", "valid JSON (<parser>); refusing", text, flags=re.S)
    return re.sub(r"\.\d+\.\d+\.tmp", ".<T>.tmp", text)


def norm_snapshot(root: Path) -> dict:
    """Backup names carry a clock timestamp: they are renamed by their order (names sort chronologically) before comparing."""
    snap = snapshot(root)
    ranks = {k: i for i, k in enumerate(sorted(k for k in snap if re.search(r"settings\.\d{8}T\d{9}Z", k)))}
    return {(f"backup#{ranks[k]}" if k in ranks else norm(k, root)): [norm(x, root) if isinstance(x, str) else x for x in v] for k, v in snap.items()}


def sandbox(base: Path, name: str, build) -> Path:
    root = Path(os.path.realpath(base)) / name
    (root / "home").mkdir(parents=True)
    build(root)
    return root


def plain(r, text=SAMPLE):
    (r / "settings.json").write_text(text)


def run_both(tmp_path, build, runs, env_extra=None):
    """`runs` is a list of argv lists (`{R}` -> sandbox root), run in order in both sandboxes; every step is compared."""
    a, b = sandbox(tmp_path, "v9", build), sandbox(tmp_path, "py", build)
    for argv in runs:
        res = []
        for root, run in ((a, run_v9), (b, run_py)):
            env = {**base_env(root / "home"), **{k: v.replace("{R}", str(root)) for k, v in (env_extra or {}).items()}}
            p = run("setup", [x.replace("{R}", str(root)) for x in argv], env, cwd=root)  # a relative --data-dir resolves inside the sandbox
            res.append((p.returncode, norm_prog(norm(p.stdout, root)), norm_prog(norm(p.stderr, root))))
        assert res[0] == res[1], f"{argv}: v9 {res[0]} / py {res[1]}"
    assert norm_snapshot(b) == norm_snapshot(a)
    return res[0]


S = ["--settings", "{R}/settings.json", "--data-dir", "{R}/data"]
ARGVS = [
    [], ["--json"], ["--mode", "plan"], ["--mode", "plan", "--json"], ["--mode", "plan", "--apply"], ["--mode", "plan", "--apply", "--json"], ["--mode", "default"], ["--mode", "default", "--apply"],
    ["--mode", "default", "--apply", "--json"], ["--mode", "bypassPermissions"], ["--mode", "bypassPermissions", "--json"], ["--mode", "bypassPermissions", "--apply"], ["--mode", "bypassPermissions", "--apply", "--json"],
    ["--mode", "acceptEdits"], ["--mode", "yolo"], ["--mode", "yolo", "--apply"], ["--mode", "yolo", "--json"], ["--mode", "bypassPermissions "], ["--mode", "auto", "--mode", "plan", "--apply"],
    ["--restore"], ["--restore", "--json"], ["--restore", "--apply"], ["--restore", "nope.json"], ["--restore", "nope.json", "--apply", "--json"],
    ["--deny-profile", "install"], ["--deny-profile", "install", "--json"], ["--deny-profile", "install", "--apply"], ["--deny-profile", "install", "--apply", "--json"], ["--deny-profile", "remove"],
    ["--deny-profile", "remove", "--apply"], ["--deny-profile", "bogus"], ["--deny-profile", "bogus", "--json"], ["--deny-profile"], ["--deny-profile", "install", "--deny-profile", "remove"],
    ["--deny-profile", "install", "--mode", "plan"], ["--deny-profile", "remove", "--restore"], ["--restore", "--mode", "plan"], ["--apply"], ["--apply", "--json"], ["--bogus"], ["--bogus", "--json"],
    ["--mode"], ["--mode", "--apply"], ["--mode", ""], ["--json", "--mode"], ["--settings"], ["--data-dir"], ["--help"], ["-h"], ["--bogus", "-h"], ["--mode", "--help"], ["plan"], ["-x"],
]
BUILDS = {"plain": plain, "missing": lambda r: None, "invalid": lambda r: plain(r, "{ nope"), "not-object": lambda r: plain(r, "[]"), "tabs": lambda r: plain(r, SAMPLE.replace("  ", "\t")), "empty": lambda r: plain(r, "")}


@pytest.mark.parametrize("argv", ARGVS, ids=[" ".join(a) or "no-args" for a in ARGVS])
def test_every_argv_matches_v9_on_a_plain_settings_file(tmp_path, argv):
    run_both(tmp_path, plain, [[*argv, *S]])


@pytest.mark.parametrize("build", list(BUILDS), ids=list(BUILDS))
def test_the_state_of_the_settings_file_matches_v9(tmp_path, build):
    argvs = [[], ["--mode", "plan"], ["--mode", "plan", "--apply"], ["--deny-profile", "install"], ["--deny-profile", "install", "--apply"], ["--restore"], ["--restore", "--apply"], ["--deny-profile", "remove", "--apply"]]
    run_both(tmp_path, BUILDS[build], [[*a, *S] for a in argvs])


def test_a_full_session_of_changes_and_undos_matches_v9(tmp_path):
    steps = [["--mode", "plan", "--apply"], ["--restore"], ["--restore", "--apply"], ["--restore", "--apply"], ["--deny-profile", "install", "--apply"], [], ["--deny-profile", "remove", "--apply"],
             ["--mode", "bypassPermissions", "--apply", "--json"], ["--restore", "--apply", "--json"], ["--deny-profile", "install", "--apply", "--json"], ["--restore", "--apply"], ["--deny-profile", "remove", "--apply"], ["--json"]]
    run_both(tmp_path, plain, [[*a, *S] for a in steps])


def test_a_symlinked_and_a_directory_settings_file_match_v9(tmp_path):
    def link(r):
        (r / "real.json").write_text(SAMPLE)
        os.symlink(r / "real.json", r / "settings.json")

    def dangling(r):
        os.symlink(r / "nowhere.json", r / "settings.json")

    def adir(r):
        (r / "settings.json").mkdir()

    for name, build in (("link", link), ("dangling", dangling), ("dir", adir)):
        sub = tmp_path / name
        sub.mkdir()
        run_both(sub, build, [[*a, *S] for a in ([], ["--mode", "plan"], ["--mode", "plan", "--apply"], ["--restore", "--apply"], ["--deny-profile", "install", "--apply"], ["--mode", "plan", "--apply", "--json"])])


@pytest.mark.skipif(IS_ROOT, reason="root bypasses file modes")
def test_read_only_and_unreadable_settings_match_v9(tmp_path):
    for i, mode in enumerate((0o400, 0o000)):
        sub = tmp_path / str(i)
        sub.mkdir()

        def build(r, m=mode):
            plain(r)
            os.chmod(r / "settings.json", m)

        try:
            run_both(sub, build, [[*a, *S] for a in ([], ["--mode", "plan"], ["--mode", "plan", "--apply"], ["--deny-profile", "install", "--apply"], ["--restore", "--apply"])])
        finally:
            for f in sub.glob("*/settings.json"):
                os.chmod(f, 0o600)


def test_the_default_paths_come_from_the_sandbox_environment(tmp_path):
    cfg = {"CLAUDE_CONFIG_DIR": "{R}/cfg"}

    def build(r):
        (r / "cfg").mkdir()
        (r / "cfg" / "settings.json").write_text(SAMPLE)
        (r / "home" / ".claude").mkdir()
        (r / "home" / ".claude" / "settings.json").write_text(SAMPLE.replace("opus", "sonnet"))

    for env in ({}, cfg, {**cfg, "ODD_CLAUDE_DATA": "{R}/data-env"}, {"ODD_CLAUDE_HOME": "{R}/odd"}, {"ODD_CLAUDE_HOME": "{R}/odd", "CLAUDE_PLUGIN_DATA": "{R}/plugin"}, {"CLAUDE_CONFIG_DIR": ""}, {"CLAUDE_CONFIG_DIR": "{R}/cfg/../cfg//"}):
        sub = tmp_path / str(abs(hash(json.dumps(env, sort_keys=True))))
        sub.mkdir()
        run_both(sub, build, [[], ["--json"], ["--mode", "plan", "--apply"], ["--restore"], ["--restore", "--apply"], ["--deny-profile", "install", "--apply"], []], env_extra=env)


def test_a_relative_and_a_dot_dot_data_dir_match_v9(tmp_path):
    run_both(tmp_path, plain, [["--mode", "plan", "--apply", "--settings", "{R}/settings.json", "--data-dir", "relative/data"], ["--settings", "{R}/settings.json", "--data-dir", "relative/data"],
                               ["--mode", "plan", "--apply", "--settings", "{R}/settings.json", "--data-dir", "{R}/x/../data//"], ["--restore", "--settings", "{R}/./settings.json", "--data-dir", "{R}/data"]])


def test_non_ascii_settings_match_v9(tmp_path):
    text = '{\n  "model": "ópus 😀 \\u00e9 \\ud800",\n  "permissions": {"allow": ["Bash(ls é)"]}\n}\n'
    run_both(tmp_path, lambda r: plain(r, text), [[*a, *S] for a in (["--mode", "plan"], ["--mode", "plan", "--apply"], ["--restore", "--apply"], ["--deny-profile", "install", "--apply", "--json"])])
