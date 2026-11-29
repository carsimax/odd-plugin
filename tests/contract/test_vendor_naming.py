import os
import re
from pathlib import Path

from .impl import PLUGIN_ROOT, REPO_ROOT, VENDOR_ROOT, run

# Forbidden words are assembled at runtime so this file passes its own check.
G = "gen" + "tle"


def test_payload_tree_passes_naming_check():
    """the plugin tree passes the naming check (the vendored corpus is outside it)"""
    r = run("check-naming", [str(PLUGIN_ROOT)])
    assert r.returncode == 0, r.stderr
    assert not (PLUGIN_ROOT / "test-fixtures").exists()


def test_sources_md_records_upstream_commits_paths_and_mit_attribution():
    """SOURCES.md records upstream commits, paths, and MIT attribution"""
    md = (REPO_ROOT / "test-fixtures" / "review" / "SOURCES.md").read_text()
    assert re.search(r"08317b9589598f99ebcc00498c39a60f352f05e4", md)
    assert re.search(r"39a01a53a11f8d74d3d4884669a320a607381dec", md)
    assert re.search(r"MIT", md)
    assert re.search(r"contracts/review-integration/v2", md)
    assert re.search(r"review-provider-contract-mirror/v1\.6\.0", md)
    for line in md.split("\n"):
        if re.search(G + "[-_]", line, re.I):
            assert re.search(r"odd-check: allow", line), line
    assert (VENDOR_ROOT / "review-integration" / "LICENSE").exists()
    assert (VENDOR_ROOT / "provider-mirror" / "LICENSE").exists()
