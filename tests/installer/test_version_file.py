"""S4: staging a version writes <versionDir>/VERSION; the shared status line reads ../VERSION and ignores ../package.json."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from installer.kit import make_home, make_source, read
from odd_claude.installer.payload import payload_would_change, stage_payload

SL = Path(__file__).resolve().parents[2] / "payload" / "statusline" / "statusline.sh"
INPUT = json.dumps({"model": {"display_name": "M"}, "workspace": {"current_dir": "/nonexistent-dir", "repo": {"name": "demo"}}})
needs_jq = pytest.mark.skipif(shutil.which("jq") is None, reason="jq is not installed")


def line(script, home, root):
    r = subprocess.run(["/bin/bash", script], input=INPUT, capture_output=True, text=True, env={"PATH": os.environ["PATH"], "HOME": str(home)})
    assert r.returncode == 0 and r.stderr == ""
    return r.stdout


def test_stage_payload_writes_the_version_file(tmp_path):
    h = make_home(tmp_path)
    r = stage_payload(make_source(tmp_path), h.paths, "3.1.4")
    assert read(os.path.join(r.version_dir, "VERSION")) == "3.1.4\n"


def test_the_version_file_is_part_of_the_staged_tree_so_a_restage_is_unchanged_and_a_new_version_is_not(tmp_path):
    h = make_home(tmp_path)
    src = make_source(tmp_path)
    stage_payload(src, h.paths, "3.1.4")
    assert payload_would_change(src, h.paths, "3.1.4") is False
    assert stage_payload(src, h.paths, "3.1.4").changed is False
    assert read(os.path.join(stage_payload(src, h.paths, "3.1.5").version_dir, "VERSION")) == "3.1.5\n"


@needs_jq
def test_a_staged_v10_install_status_line_prints_the_installed_version(tmp_path):
    h = make_home(tmp_path)
    src = make_source(tmp_path)
    shutil.copytree(SL.parent, os.path.join(src, "statusline"))
    stage_payload(src, h.paths, "10.0.0")
    out = line(os.path.join(h.paths.current_link, "statusline", "statusline.sh"), h.home, None)
    assert "odd v10.0.0" in out and not os.path.exists(os.path.join(h.paths.current_link, "package.json"))


@needs_jq
def test_the_status_line_reads_the_version_file_and_ignores_package_json(tmp_path):
    root = tmp_path / "r"
    (root / "statusline").mkdir(parents=True)
    shutil.copy(SL, root / "statusline" / "statusline.sh")
    (root / "package.json").write_text('{"version":"9.2.0"}')
    assert "odd v" not in line(str(root / "statusline" / "statusline.sh"), tmp_path, None)
    (root / "VERSION").write_text("10.0.0\n")
    assert "odd v10.0.0" in line(str(root / "statusline" / "statusline.sh"), tmp_path, None)
    (root / "VERSION").write_text("")
    assert "odd v" not in line(str(root / "statusline" / "statusline.sh"), tmp_path, None)
