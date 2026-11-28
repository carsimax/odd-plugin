"""Port of v9 cli/profiles.spec.ts (2 `test(` calls)."""
import os
import re

from odd_claude.cli.profiles import profiles_cli


def test_with_no_stored_profile_show_prints_the_balanced_table_and_writes_nothing(tmp_path):
    r = profiles_cli(["show", "--data-dir", str(tmp_path)], {})
    assert r.exit_code == 0 and r.stderr == ""
    assert r.stdout.startswith("active: balanced")
    for row in (r"review-refuter\s+opus\s+medium", r"review-validator\s+opus\s+medium", r"odd-explore\s+haiku\s+medium", r"odd-verify\s+opus\s+medium", r"odd-jd-judge-b\s+sonnet\s+medium"):
        assert re.search(row, r.stdout), row
    assert os.listdir(tmp_path) == []


def test_use_economy_then_clear_goes_back_to_balanced(tmp_path):
    def run(*a):
        return profiles_cli([*a, "--data-dir", str(tmp_path)], {})

    assert run("use", "economy").exit_code == 0
    assert run("show").stdout.startswith("active: economy")
    cleared = run("clear")
    assert cleared.exit_code == 0 and "balanced" in cleared.stdout
    assert re.search(r"^active: balanced[\s\S]*review-refuter\s+opus", run("show").stdout)
    assert "* balanced" in run("list").stdout


def test_usage_and_invalid_value_errors(tmp_path):
    d = ["--data-dir", str(tmp_path)]
    assert profiles_cli(["--bogus"], {}).exit_code == 2
    assert profiles_cli(["use", *d], {}).stderr.startswith("error: use needs exactly one profile name\n")
    bad = profiles_cli(["use", "nope", *d], {})
    assert bad.exit_code == 1 and bad.stdout == "" and bad.stderr.startswith("error: ")
    assert os.listdir(tmp_path) == []
