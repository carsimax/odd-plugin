"""Differential: the pure update functions against the compiled v9 `installer/update.js` on the same inputs."""
import pytest

from lib.v9_oracle import DIST, needs_v9, v9_many
from odd_claude.installer.update import compare_versions

pytestmark = [needs_v9, pytest.mark.skipif(not (DIST / "installer" / "update.js").is_file(), reason="v9 dist/installer/update.js missing")]

VERSIONS = ["1.10.0", "1.9.0", "1.2.3", "0.9.9", "1.0.0", "v2.0.0", "1.99.99", "1.0.0-rc.1", "1.0.0-rc.2", "1.0.0-rc.10", "1.0.0-beta", "1.0.0-1", "1.0.0-alpha.1", "1.0.0-alpha", "1.0", "1.0.0.0", "2.0.0+build", "x.y"]


def test_compare_versions_matches_v9_for_every_pair():
    calls = [[a, b] for a in VERSIONS for b in VERSIONS]
    assert [compare_versions(*c) for c in calls] == v9_many("installer/update", "compareVersions", calls)

