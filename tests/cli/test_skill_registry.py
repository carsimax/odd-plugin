"""The skill-registry CLI: usage errors and a forced refresh in a sandbox (the refresh logic is tested in tests/lib/test_skill_registry.py)."""
from odd_claude.cli.skill_registry import skill_registry_cli


def refresh(argv, home, cwd):
    return skill_registry_cli(argv, str(home), [], {}, lambda c, t: [], str(cwd))


def test_usage_errors_exit_2(tmp_path):
    r = refresh(["--cwd"], tmp_path, tmp_path)
    assert (r.exit_code, r.stdout) == (2, "") and r.stderr == "error: usage: --cwd needs a value\nusage: odd-claude skill-registry [--cwd <dir>] [--force]"
    assert refresh(["--bogus"], tmp_path, tmp_path).stderr.startswith("error: usage: unknown argument --bogus\n")


def test_forced_refresh_writes_then_reports_unchanged(tmp_path):
    first = refresh(["--force"], tmp_path / "home", tmp_path)
    assert first.exit_code == 0 and first.stdout == f"skill registry: 0 skills written to {tmp_path}/.atl/skill-registry.md"
    assert refresh(["--force"], tmp_path / "home", tmp_path).stdout == f"skill registry: 0 skills unchanged in {tmp_path}/.atl/skill-registry.md"
