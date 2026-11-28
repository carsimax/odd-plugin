"""Port of v9 installer/managed-settings.spec.ts. Every test works under tmp_path."""
import json
import os
import stat

import pytest

from odd_claude.installer.managed_settings import ManagedPaths, apply_managed_settings, read_odd_state, restore_managed_settings


@pytest.fixture
def sb(tmp_path):
    class S:
        dir = str(tmp_path)
        settings = str(tmp_path / "settings.json")
        paths = ManagedPaths(str(tmp_path / "settings.json"), str(tmp_path / "odd" / "settings-state.json"), str(tmp_path / "odd" / "backups"))

        def init(self, text):
            with open(self.settings, "w") as f:
                f.write(text)

        def read(self):
            with open(self.settings) as f:
                return json.load(f)

    return S()


def ch(path, value):
    return {"path": path, "value": value}


def test_apply_sets_values_keeps_unknown_keys_writes_2space_json_and_0600_backup(sb):
    sb.init('{"theme":"dark","env":{"A":"1"}}')
    r = apply_managed_settings(sb.paths, [ch(["outputStyle"], "odd"), ch(["enabledPlugins", "x@builtin"], False)])
    assert r.status == "applied"
    with open(sb.settings) as f:
        assert f.read() == json.dumps({"theme": "dark", "env": {"A": "1"}, "outputStyle": "odd", "enabledPlugins": {"x@builtin": False}}, indent=2) + "\n"
    backups = os.listdir(sb.paths.backup_dir)
    assert len(backups) == 1
    bp = os.path.join(sb.paths.backup_dir, backups[0])
    with open(bp) as f:
        assert f.read() == '{"theme":"dark","env":{"A":"1"}}'
    assert stat.S_IMODE(os.stat(bp).st_mode) == 0o600
    assert r.backup_path == bp


def test_apply_creates_settings_when_absent_and_restore_removes_the_key(sb):
    assert apply_managed_settings(sb.paths, [ch(["outputStyle"], "odd")]).status == "applied"
    assert sb.read() == {"outputStyle": "odd"}
    assert not os.path.exists(sb.paths.backup_dir)
    r = restore_managed_settings(sb.paths)
    assert r.restored == [["outputStyle"]]
    assert sb.read() == {}


def test_restore_puts_back_previous_value_or_deletes_absent_key_pruning_parents(sb):
    sb.init('{"outputStyle":"concise","keep":1}')
    apply_managed_settings(sb.paths, [ch(["outputStyle"], "odd"), ch(["enabledPlugins", "x@builtin"], False)])
    r = restore_managed_settings(sb.paths)
    assert r.status == "applied"
    assert r.kept == []
    assert sb.read() == {"outputStyle": "concise", "keep": 1}
    assert restore_managed_settings(sb.paths).status == "unchanged"


def test_reapply_keeps_the_original_previous_value(sb):
    sb.init('{"outputStyle":"concise"}')
    apply_managed_settings(sb.paths, [ch(["outputStyle"], "odd")])
    assert apply_managed_settings(sb.paths, [ch(["outputStyle"], "odd")]).status == "unchanged"
    apply_managed_settings(sb.paths, [ch(["outputStyle"], "odd2")])
    restore_managed_settings(sb.paths)
    assert sb.read() == {"outputStyle": "concise"}


def test_restore_keeps_and_reports_a_value_the_user_changed(sb):
    sb.init('{"outputStyle":"concise"}')
    apply_managed_settings(sb.paths, [ch(["outputStyle"], "odd"), ch(["statusLine"], {"type": "command", "command": "x"})])
    sb.init(json.dumps({"outputStyle": "mine", "statusLine": {"type": "command", "command": "x"}}))
    r = restore_managed_settings(sb.paths)
    assert r.restored == [["statusLine"]]
    assert len(r.kept) == 1 and r.kept[0]["path"] == ["outputStyle"]
    assert r.kept[0]["reason"] == "outputStyle was changed after install; kept your value"
    assert sb.read() == {"outputStyle": "mine"}


def test_restore_can_be_limited_to_some_paths(sb):
    sb.init("{}")
    apply_managed_settings(sb.paths, [ch(["a"], 1), ch(["b"], 2)])
    restore_managed_settings(sb.paths, [["a"]])
    assert sb.read() == {"b": 2}
    assert restore_managed_settings(sb.paths, []).status == "unchanged"  # an empty selection restores nothing


def test_invalid_json_aborts_with_clear_error_and_writes_nothing(sb):
    sb.init("{ not json")
    r = apply_managed_settings(sb.paths, [ch(["outputStyle"], "odd")])
    assert r.status == "error"
    assert "not valid JSON" in r.error
    with open(sb.settings) as f:
        assert f.read() == "{ not json"
    assert not os.path.exists(sb.paths.backup_dir)
    assert not os.path.exists(sb.paths.state_path)
    assert restore_managed_settings(sb.paths).status == "unchanged"


def test_non_object_intermediate_aborts_without_writing(sb):
    sb.init('{"enabledPlugins":"oops"}')
    r = apply_managed_settings(sb.paths, [ch(["enabledPlugins", "x@builtin"], False)])
    assert r.status == "error"
    assert r.error == 'settings key "enabledPlugins" is not an object; refusing to modify it'
    with open(sb.settings) as f:
        assert f.read() == '{"enabledPlugins":"oops"}'
    assert not os.path.exists(sb.paths.state_path)


def test_symlinked_settings_keeps_its_link_and_updates_the_target(sb):
    target = os.path.join(sb.dir, "real.json")
    with open(target, "w") as f:
        f.write("{}")
    os.symlink(target, sb.settings)
    apply_managed_settings(sb.paths, [ch(["outputStyle"], "odd")])
    assert os.path.islink(sb.settings)
    with open(target) as f:
        assert json.load(f) == {"outputStyle": "odd"}


def test_corrupt_state_is_an_error_not_an_empty_ledger_and_a_missing_one_is_empty(sb):
    sb.init("{}")
    assert read_odd_state(sb.paths.state_path) == {}
    os.makedirs(os.path.dirname(sb.paths.state_path))
    with open(sb.paths.state_path, "w") as f:
        f.write("{nope")
    with pytest.raises(ValueError, match="not valid JSON"):
        read_odd_state(sb.paths.state_path)
    with pytest.raises(ValueError, match="not valid JSON"):
        apply_managed_settings(sb.paths, [ch(["a"], 1)])
    assert sb.read() == {}
    with open(sb.paths.state_path) as f:
        assert f.read() == "{nope"


def test_strict_equality_true_is_not_one(sb):
    # JS isDeepStrictEqual distinguishes true from 1: a user value 1 where we wrote true is "changed after install".
    sb.init("{}")
    apply_managed_settings(sb.paths, [ch(["flag"], True)])
    sb.init('{"flag": 1}')
    r = restore_managed_settings(sb.paths)
    assert r.restored == [] and len(r.kept) == 1
    assert sb.read() == {"flag": 1}


def test_state_file_is_0600_versioned_and_preserves_foreign_keys(sb):
    os.makedirs(os.path.dirname(sb.paths.state_path))
    with open(sb.paths.state_path, "w") as f:
        f.write('{"update":{"x":1},"version":1}')
    apply_managed_settings(sb.paths, [ch(["a"], 1)])
    assert stat.S_IMODE(os.stat(sb.paths.state_path).st_mode) == 0o600
    with open(sb.paths.state_path) as f:
        st = json.load(f)
    assert st["update"] == {"x": 1} and st["version"] == 1
    assert st["settings"]['["a"]'] == {"path": ["a"], "previous": {"present": False}, "written": 1}
