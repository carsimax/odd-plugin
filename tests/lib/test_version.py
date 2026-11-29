"""Port of v9 lib/version.spec.ts: the version comes from `pyproject.toml` (the install root's single source of truth)."""
import re
import tomllib
from pathlib import Path

import pytest
from odd_claude.lib.version import plugin_version

ROOT = Path(__file__).resolve().parents[2]


def test_plugin_version_matches_pyproject_and_is_semver():
    manifest = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert plugin_version() == manifest["project"]["version"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", plugin_version())


def test_plugin_version_reads_the_pyproject_of_the_given_root(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\nversion = "9.8.7"\n', encoding="utf-8")
    assert plugin_version(str(tmp_path)) == "9.8.7"
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\n', encoding="utf-8")
    with pytest.raises(Exception, match="version"):
        plugin_version(str(tmp_path))
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = 9\n', encoding="utf-8")
    with pytest.raises(Exception, match="pyproject.toml has no string `version`"):
        plugin_version(str(tmp_path))


def test_a_root_without_pyproject_fails():
    with pytest.raises(OSError):
        plugin_version("/nonexistent-odd-root")


def test_version_is_10_1_0_and_orders_above_the_last_ts_release():
    from odd_claude.installer.payload import compare_versions

    assert plugin_version() == "10.1.0"
    assert compare_versions(plugin_version(), "9.2.0") == 1
    assert compare_versions("9.2.0", plugin_version()) == -1


def test_without_a_pyproject_the_version_comes_from_the_installed_metadata(monkeypatch):
    from importlib import metadata

    import odd_claude.lib.version as v

    # An installed wheel has no pyproject.toml three levels above the package: point the default root at an empty directory.
    class Gone:
        def resolve(self):
            return self

        parents = [None] * 3 + [Path("/nonexistent-odd-claude-root")]

    monkeypatch.setattr(v, "Path", lambda *_a, **_k: Gone())
    monkeypatch.setattr(metadata, "version", lambda name: "10.0.0" if name == "odd-claude" else pytest.fail(name))
    assert v.plugin_version() == "10.0.0"
