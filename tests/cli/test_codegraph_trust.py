"""The codegraph-trust CLI (no v9 spec): trust, list, untrust, errors; parity is in test_diff_codegraph_trust."""
import os

from odd_claude.cli.codegraph_trust import codegraph_trust_cli


def test_trust_list_untrust_roundtrip(tmp_path):
    d = ["--data-dir", str(tmp_path)]
    proj = str(tmp_path / "proj")
    assert codegraph_trust_cli(d, {}).stdout == "no trusted projects"
    t = codegraph_trust_cli(["--action", "trust", "--cwd", proj, *d], {})
    assert t.exit_code == 0 and t.stdout.startswith(f"trusted: {proj}\n")
    assert codegraph_trust_cli(d, {}).stdout == proj
    assert codegraph_trust_cli(["--action", "untrust", "--cwd", proj, *d], {}).stdout == f"untrusted: {proj}"
    assert codegraph_trust_cli(d, {}).stdout == "no trusted projects"


def test_errors_write_nothing(tmp_path):
    bad = codegraph_trust_cli(["--action", "x", "--data-dir", str(tmp_path)], {})
    assert (bad.exit_code, bad.stdout) == (1, "") and bad.stderr == 'error: invalid action "x"; available actions: trust, untrust, list'
    assert codegraph_trust_cli(["--cwd"], {}).exit_code == 2
    assert codegraph_trust_cli(["--nope"], {}).stderr.startswith("error: usage: unknown argument --nope\n")
    assert os.listdir(tmp_path) == []
