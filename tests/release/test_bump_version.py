"""scripts/bump_version.py through its CLI: edits pyproject.toml `version` in place, rejects bad semver and downgrades, leaves the file untouched on failure."""
import pytest

from release.kit import make_layout, run_script

PYPROJECT = '# header\n[project]\nname = "odd-claude"\nversion = "5.3.0"   # keep me\nrequires-python = ">=3.14"\n\n[tool.x]\nversion = "0.1"\n'


@pytest.fixture
def lay(tmp_path):
    root = make_layout(tmp_path, scripts=("bump_version.py",))
    (root / "pyproject.toml").write_text(PYPROJECT)
    return root


def bump(root, *args):
    return run_script(root, "bump_version.py", list(args))


def test_updates_only_the_project_version_preserving_the_rest(lay):
    r = bump(lay, "5.4.0")
    assert r.returncode == 0 and r.stderr == ""
    assert r.stdout == f"{lay / 'pyproject.toml'}: 5.4.0\n"
    assert (lay / "pyproject.toml").read_text() == PYPROJECT.replace('version = "5.3.0"', 'version = "5.4.0"')


def test_accepts_a_prerelease_above_the_current_version(lay):
    assert bump(lay, "6.0.0-rc.1").returncode == 0
    assert 'version = "6.0.0-rc.1"   # keep me' in (lay / "pyproject.toml").read_text()


@pytest.mark.parametrize("v", ["5.4", "v5.4.0", "01.2.3", "x"])
def test_rejects_bad_semver_leaving_the_file_untouched(lay, v):
    r = bump(lay, v)
    assert r.returncode == 1 and r.stdout == ""
    assert r.stderr == f'bump-version: invalid semver "{v}"\n'
    assert (lay / "pyproject.toml").read_text() == PYPROJECT


@pytest.mark.parametrize("v", ["5.2.9", "5.3.0-rc.1"])
def test_rejects_downgrades_including_a_prerelease_of_the_same_version(lay, v):
    r = bump(lay, v)
    assert r.returncode == 1 and r.stdout == ""
    assert r.stderr == f"bump-version: refusing downgrade 5.3.0 -> {v} (use --allow-downgrade)\n"
    assert (lay / "pyproject.toml").read_text() == PYPROJECT


def test_allow_downgrade_permits_it(lay):
    assert bump(lay, "5.2.9", "--allow-downgrade").returncode == 0
    assert 'version = "5.2.9"' in (lay / "pyproject.toml").read_text()


def test_missing_version_prints_usage(lay):
    r = bump(lay)
    assert r.returncode == 1 and r.stderr == "bump-version: usage: bump_version.py <semver> [--allow-downgrade]\n"
    assert (lay / "pyproject.toml").read_text() == PYPROJECT


def test_a_pyproject_without_a_project_version_fails_untouched(lay):
    (lay / "pyproject.toml").write_text('[project]\nname = "x"\n[tool.x]\nversion = "0.1"\n')
    r = bump(lay, "1.0.0")
    assert r.returncode == 1 and 'no "version" field' in r.stderr
    assert (lay / "pyproject.toml").read_text() == '[project]\nname = "x"\n[tool.x]\nversion = "0.1"\n'
