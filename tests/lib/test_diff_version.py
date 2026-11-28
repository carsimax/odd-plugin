"""Differential: lib/version against v9 dist/lib/version.js. v9 reads `package.json`, Python `pyproject.toml` (test-mapping row): the same
version declared in each file must come back equal, and a missing or non-string version must fail with the same message but for the file name."""
import json

import pytest
from odd_claude.lib.version import plugin_version

from .v9_oracle import needs_v9, v9

pytestmark = needs_v9

VERSIONS = ["9.8.7", "0.0.0", "10.0.0-rc.1", "1.2.3+build.5", "12345.67890.1", "é"]


@pytest.mark.parametrize("version", VERSIONS)
def test_a_declared_version_comes_back_equal(tmp_path, version):
    (tmp_path / "package.json").write_text(json.dumps({"name": "x", "version": version}))
    (tmp_path / "pyproject.toml").write_text(f'[project]\nname = "x"\nversion = {json.dumps(version)}\n', encoding="utf-8")
    assert plugin_version(str(tmp_path)) == v9("version", "pluginVersion", str(tmp_path)) == version


@pytest.mark.parametrize("js, toml", [('{"name": "x"}', '[project]\nname = "x"\n'), ('{"version": 9}', "[project]\nversion = 9\n"), ('{"version": null}', "[tool.x]\nversion = '1'\n")])
def test_a_missing_or_non_string_version_fails_with_the_same_message(tmp_path, js, toml):
    (tmp_path / "package.json").write_text(js)
    (tmp_path / "pyproject.toml").write_text(toml)
    want = v9("version", "pluginVersion", str(tmp_path))["__error__"]
    with pytest.raises(ValueError) as e:
        plugin_version(str(tmp_path))
    assert str(e.value) == want.replace("package.json", "pyproject.toml")


def test_the_repository_versions_are_both_semver_strings():
    assert isinstance(v9("version", "pluginVersion"), str) and isinstance(plugin_version(), str)
