"""Black-box test of the retro CLI entry."""
import re

from .impl import run


def test_retro_cli_as_a_script_prints_digest_and_exits_0_on_bad_input():
    """retro CLI as a script: prints the digest and exits 0 on bad input"""
    r = run("retro", ["--transcript", "nope"])
    assert r.returncode == 0
    assert re.search(r"^Invalid transcript path", r.stdout)
