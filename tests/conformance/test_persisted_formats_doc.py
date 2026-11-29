"""The persisted-formats contract keeps the data dir and file name definitions."""
from pathlib import Path

DOC = (Path(__file__).resolve().parents[2] / "docs/contracts/persisted-formats.md").read_text()


def test_data_dir_definition_is_present():
    assert "In every section `<dataDir>` is the resolved data dir (see Data dir env)." in DOC


def test_safe_segment_definition_is_present():
    assert (
        "File names use `safe_segment(id)`: every character outside `[A-Za-z0-9_-]` becomes `_`, "
        "truncated to 128 characters, empty becomes `_`."
    ) in DOC
