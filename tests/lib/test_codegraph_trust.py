"""Port of v9 lib/codegraph-trust.spec.ts (the 2 library cases; the 3rd is the trust CLI, Phase 5) plus malformed-entry cases."""
import json

import pytest

from odd_claude.lib.codegraph_trust import is_trusted_project, list_trusted_projects, trust_project, untrust_project
from odd_claude.lib.state import StateOptions


def test_default_untrusted_per_project_untrust_reverts(tmp_path):
    o = StateOptions(data_dir=str(tmp_path))
    assert is_trusted_project("/a/proj", {}, o) is False
    trust_project("/a/proj", o)
    assert is_trusted_project("/a/proj", {}, o) is True
    assert is_trusted_project("/a/proj/", {}, o) is True
    assert is_trusted_project("/a/other", {}, o) is False
    trust_project("/a/proj", o)  # idempotent
    assert list_trusted_projects(o) == ["/a/proj"]
    untrust_project("/a/proj", o)
    assert is_trusted_project("/a/proj", {}, o) is False


def test_env_var_ignored_and_no_data_dir_means_untrusted_never_raises():
    assert is_trusted_project("/x", {"ODD_CLAUDE_CODEGRAPH_WARMUP": "1"}, StateOptions(data_dir="/nonexistent-odd-dir")) is False
    assert is_trusted_project("/x", {}, StateOptions(env={"ODD_CLAUDE_HOME": "/nonexistent-odd-home"})) is False
    assert is_trusted_project("/x", {}, StateOptions(data_dir="relative/dir")) is False  # resolve_data_dir raises: still untrusted


def test_persisted_format_and_malformed_entries_rejected(tmp_path):
    o = StateOptions(data_dir=str(tmp_path))
    trust_project("/a/proj", o)
    assert (tmp_path / "codegraph-trust.json").read_text() == '{\n  "version": 1,\n  "sessionId": "codegraph-trust",\n  "data": {\n    "projects": [\n      "/a/proj"\n    ]\n  }\n}\n'
    f = tmp_path / "codegraph-trust.json"
    env = lambda data: f.write_text(json.dumps({"version": 1, "sessionId": "codegraph-trust", "data": data}))  # noqa: E731
    env({"projects": ["/a/proj", 5, None, {"x": 1}, "/b"]})
    assert list_trusted_projects(o) == ["/a/proj", "/b"]  # non-strings dropped
    for bad in ({"projects": "/a/proj"}, {"projects": {"0": "/a/proj"}}, {"projects": None}, {}, []):
        env(bad)
        assert list_trusted_projects(o) == [] and not is_trusted_project("/a/proj", {}, o)
    f.write_text(json.dumps({"version": 2, "data": {"projects": ["/a/proj"]}}))  # another schema version
    assert not is_trusted_project("/a/proj", {}, o)
    f.write_text("{not json")
    assert list_trusted_projects(o) == []
    # a relative path is trusted only as its resolved absolute form
    env({"projects": ["rel"]})
    assert not is_trusted_project("rel", {}, o)


def test_trust_and_untrust_without_data_dir_raise_and_untrust_keeps_others(tmp_path):
    with pytest.raises(ValueError, match="data dir must be an absolute path"):
        trust_project("/a", StateOptions(data_dir="rel"))
    o = StateOptions(data_dir=str(tmp_path))
    trust_project("/a", o)
    trust_project("/b", o)
    untrust_project("/a", o)
    untrust_project("/never", o)
    assert list_trusted_projects(o) == ["/b"]
