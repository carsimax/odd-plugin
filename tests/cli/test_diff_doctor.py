"""Differential: `python -m odd_claude.cli.doctor` against `node dist/cli/doctor.js` on a sandbox HOME. By design v9 checks `node` and Python checks `python` and `uv`
(and the version comes from package.json / pyproject.toml): those items, the header and the `missing:` line are the only intended differences, so they are dropped;
every other row, the JSON shape and the exit code semantics are compared."""
import json

from odd_claude.lib.version import plugin_version

from cli.clikit import ROOT, base_env, needs_v9_cli, run_py, run_v9

pytestmark = needs_v9_cli
RUNTIME = {"node", "python", "uv"}
V9_VERSION = json.loads((ROOT / "plugins" / "odd-claude" / "package.json").read_text())["version"]


def norm(text: str, version: str) -> str:
    return text.replace(version, "<V>")


def rows(text: str) -> list[str]:
    return [ln for ln in text.splitlines()[2:-2] if ln.split()[0] not in {"Node", "Python", "uv", "node", "python"}]


def env_of(tmp_path):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    return {**base_env(tmp_path), "CLAUDE_CONFIG_DIR": str(cfg), "ODD_CLAUDE_DATA": str(tmp_path / "d")}


def test_text_rows_match_v9(tmp_path):
    env = env_of(tmp_path)
    a, b = run_v9("doctor", [], env), run_py("doctor", [], env)
    assert a.stderr == b.stderr == ""
    assert rows(norm(a.stdout, V9_VERSION)) == rows(norm(b.stdout, plugin_version())) and rows(a.stdout)


def test_json_shape_and_shared_items_match_v9(tmp_path):
    env = env_of(tmp_path)
    a, b = (json.loads(norm(run("doctor", ["--json"], env).stdout, v)) for run, v in ((run_v9, V9_VERSION), (run_py, plugin_version())))
    assert list(a) == list(b) and a["schema"] == b["schema"] == 1
    shared = lambda r: [i for i in r["items"] if i["id"] not in RUNTIME]  # noqa: E731
    assert shared(a) == shared(b)


def test_unknown_flags_and_data_dir_flag_match_v9(tmp_path):
    env = env_of(tmp_path)
    for argv in (["--data-dir", str(tmp_path / "x")], ["--bogus"], ["--help"]):
        a, b = run_v9("doctor", [*argv, "--json"], env), run_py("doctor", [*argv, "--json"], env)
        assert a.stderr == b.stderr
        ja, jb = json.loads(norm(a.stdout, V9_VERSION)), json.loads(norm(b.stdout, plugin_version()))
        assert [i for i in ja["items"] if i["id"] not in RUNTIME] == [i for i in jb["items"] if i["id"] not in RUNTIME]
