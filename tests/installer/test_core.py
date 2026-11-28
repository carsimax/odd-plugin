"""Port of v9 installer/core.spec.ts (17 cases)."""
import os
import re
from pathlib import Path

import pytest

from installer.kit import agent_md, make_home, make_source, put, read
from odd_claude.installer.backup import backup_files, list_backups, restore_backup
from odd_claude.installer.manifest import read_manifest, sha256, write_manifest
from odd_claude.installer.models import (
    apply_agent_effort, apply_agent_model, build_selection, default_selection, read_selection, role_coverage, write_profile_state,
)
from odd_claude.installer.paths import resolve_install_paths
from odd_claude.installer.payload import active_version, list_versions, stage_payload
from odd_claude.installer.placeholders import resolve_placeholders
from odd_claude.installer.plan import InstallOptions, run_install, run_uninstall
from odd_claude.lib.profiles import PRESETS, PROFILE_ROLES, profile_context_line, read_profile
from odd_claude.lib.state import StateOptions, data_dir_from_env

ROOT = Path(__file__).resolve().parents[2]


def test_resolve_install_paths_defaults_env_overrides_and_data_dir_matches_runtime():
    p = resolve_install_paths({}, "/h")
    assert vars(p) == {
        "claude_dir": "/h/.claude", "odd_home": "/h/.odd-claude", "versions_dir": "/h/.odd-claude/versions",
        "current_link": "/h/.odd-claude/current", "data_dir": "/h/.odd-claude/data", "manifest_path": "/h/.odd-claude/manifest.json",
        "backups_dir": "/h/.odd-claude/backups",
    }
    q = resolve_install_paths({"CLAUDE_CONFIG_DIR": "/c", "ODD_CLAUDE_HOME": "/o"}, "/h")
    assert (q.claude_dir, q.odd_home, q.data_dir) == ("/c", "/o", "/o/data")
    assert q.data_dir == data_dir_from_env({"ODD_CLAUDE_HOME": "/o"})


def test_stage_payload_copies_into_versions_and_swaps_current_atomically(tmp_path):
    src, paths = make_source(tmp_path), make_home(tmp_path).paths
    r = stage_payload(src, paths, "1.0.0")
    assert r.changed is True
    assert r.version_dir == os.path.join(paths.versions_dir, "1.0.0")
    for rel in ["support/memory.md", "agents/odd-worker.md", "skills/odd-doctor/refs/extra.md", "output-styles/odd.md", "support/test-first.md", "hooks/hooks.json"]:
        assert os.path.exists(os.path.join(paths.versions_dir, "1.0.0", rel)), rel
    assert os.path.islink(paths.current_link)
    assert os.readlink(paths.current_link) == os.path.join("versions", "1.0.0")
    assert active_version(paths) == "1.0.0"
    assert os.listdir(paths.versions_dir) == ["1.0.0"], "no temp leftovers"
    assert sorted(os.listdir(paths.odd_home)) == ["current", "versions"]


def test_stage_payload_resolves_placeholders_in_support_leaves_skills_raw(tmp_path):
    src, paths = make_source(tmp_path), make_home(tmp_path).paths
    stage_payload(src, paths, "1.0.0")
    doc = read(os.path.join(paths.current_link, "support/verification.md"))
    assert doc == f"Support: see {paths.current_link}/support/memory.md and data {paths.data_dir}\n"
    assert "${CLAUDE_PLUGIN_ROOT}" in read(os.path.join(paths.current_link, "skills/odd-doctor/SKILL.md"))


def test_stage_payload_is_idempotent_keeps_older_versions_and_switches_current(tmp_path):
    src, paths = make_source(tmp_path), make_home(tmp_path).paths
    stage_payload(src, paths, "1.0.0")
    assert stage_payload(src, paths, "1.0.0").changed is False
    put(src, "support/memory.md", "changed doc\n")
    assert stage_payload(src, paths, "1.0.0").changed is True
    assert read(os.path.join(paths.versions_dir, "1.0.0/support/memory.md")) == "changed doc\n"
    stage_payload(src, paths, "1.1.0")
    assert list_versions(paths) == ["1.0.0", "1.1.0"]
    assert active_version(paths) == "1.1.0"
    assert sorted(os.listdir(paths.versions_dir)) == ["1.0.0", "1.1.0"]


def test_stage_payload_rejects_a_version_that_is_not_a_plain_segment_and_writes_nothing(tmp_path):
    src, paths = make_source(tmp_path), make_home(tmp_path).paths
    with pytest.raises(Exception, match="invalid version"):
        stage_payload(src, paths, "../evil")
    assert not (os.path.exists(paths.odd_home) and os.listdir(paths.odd_home))
    assert active_version(paths) is None
    assert list_versions(paths) == []


def test_stages_the_real_plugin_tree_into_a_temp_odd_home(tmp_path):
    plugin_root = ROOT / "plugins" / "odd-claude"
    paths = make_home(tmp_path).paths
    stage_payload(str(plugin_root), paths, "5.3.0")
    for rel in ["agents/odd-worker.md", "output-styles/odd.md", "rules/odd-delegation.md", "rules/odd-verification.md", "rules/odd-skills.md", "support/SOURCES.md", "skills/odd-doctor/SKILL.md", "hooks/hooks.json"]:
        assert os.path.exists(os.path.join(paths.current_link, rel)), rel
    assert not os.path.exists(os.path.join(paths.current_link, "cards")), "no cards dir in the payload"
    for f in os.listdir(os.path.join(paths.current_link, "support")):
        assert not re.search(r"\$\{CLAUDE_PLUGIN_(ROOT|DATA)\}", read(os.path.join(paths.current_link, "support", f))), f


def test_resolve_placeholders_substitutes_root_and_data_in_a_skill_line_and_a_support_line():
    v = {"root": "/o/current", "data": "/o/data"}
    skill = 'node "${CLAUDE_PLUGIN_ROOT}/dist/cli/x.js" --data-dir "${CLAUDE_PLUGIN_DATA}" --session "${CLAUDE_SESSION_ID}"'
    assert resolve_placeholders(skill, v) == 'node "/o/current/dist/cli/x.js" --data-dir "/o/data" --session "${CLAUDE_SESSION_ID}"'
    assert resolve_placeholders("see `${CLAUDE_PLUGIN_ROOT}/support/memory.md`", v) == "see `/o/current/support/memory.md`"
    assert resolve_placeholders("x", {"root": "$&", "data": "$1"}) == "x"
    assert resolve_placeholders("${CLAUDE_PLUGIN_ROOT}", {"root": "/a$&b", "data": ""}) == "/a$&b"


def test_manifest_round_trips_atomically_mode_0644_and_sha256_matches(tmp_path):
    paths = make_home(tmp_path).paths
    assert read_manifest(paths.manifest_path) is None
    m = {"version": 1, "oddVersion": "1.0.0", "installedAt": "2026-01-01T00:00:00.000Z", "files": {"a/b.md": sha256("x")}, "models": default_selection()}
    write_manifest(paths.manifest_path, m)
    assert read_manifest(paths.manifest_path) == m
    assert os.stat(paths.manifest_path).st_mode & 0o777 == 0o644
    assert sha256("abc") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    assert os.listdir(paths.odd_home) == ["manifest.json"]
    Path(paths.manifest_path).write_text("{nope")
    with pytest.raises(Exception, match="not valid JSON"):
        read_manifest(paths.manifest_path)


def test_backup_copies_existing_targets_before_a_change_and_restores_them(tmp_path):
    paths = make_home(tmp_path).paths
    put(paths.claude_dir, "skills/a/SKILL.md", "original\n")
    missing = os.path.join(paths.claude_dir, "agents/none.md")
    d = backup_files(paths, [os.path.join(paths.claude_dir, "skills/a/SKILL.md"), missing])
    assert d and d.startswith(paths.backups_dir)
    assert read(os.path.join(d, "skills/a/SKILL.md")) == "original\n"
    assert not os.path.exists(os.path.join(d, "agents/none.md"))
    [b] = list_backups(paths)
    assert b.files == ["skills/a/SKILL.md"]
    Path(paths.claude_dir, "skills/a/SKILL.md").write_text("edited\n")
    assert restore_backup(paths, b.id) == ["skills/a/SKILL.md"]
    assert read(os.path.join(paths.claude_dir, "skills/a/SKILL.md")) == "original\n"
    with pytest.raises(Exception, match="unknown backup"):
        restore_backup(paths, "nope")
    assert backup_files(paths, [missing]) is None
    with pytest.raises(Exception, match="outside"):
        backup_files(paths, [os.path.join(paths.odd_home, "x")])


def test_models_balanced_defaults_presets_selectable_overrides_make_custom():
    bal = default_selection()
    assert bal["profile"] == "balanced"
    assert bal["roles"] == {
        "odd-explore": "haiku", "odd-verify": "opus", "odd-plan-check": "sonnet", "odd-worker": "sonnet", "odd-jd-fix": "sonnet", "odd-jd-judge-a": "opus",
        "odd-jd-judge-b": "sonnet", "odd-review-readability": "sonnet", "odd-review-reliability": "sonnet", "odd-review-resilience": "sonnet", "odd-review-risk": "opus",
    }
    assert build_selection("economy")["roles"]["odd-verify"] == "haiku"
    assert build_selection("max")["roles"]["odd-worker"] == "opus"
    c = build_selection("balanced", {"odd-worker": "opus"})
    assert c["profile"] == "custom" and c["roles"]["odd-worker"] == "opus"
    assert build_selection("balanced", {"odd-worker": "sonnet"})["profile"] == "balanced"
    with pytest.raises(Exception, match="invalid profile"):
        build_selection("nope")
    with pytest.raises(Exception, match="invalid role"):
        build_selection("balanced", {"odd-nope": "opus"})
    with pytest.raises(Exception, match="invalid model"):
        build_selection("balanced", {"odd-worker": "gpt"})


def test_apply_agent_model_sets_replaces_and_keeps_everything_else_byte_identical():
    without = agent_md("odd-worker")
    assert apply_agent_model(without, "opus") == "---\nname: odd-worker\ndescription: test agent odd-worker\nmaxTurns: 5\nmodel: opus\n---\n\nBody of odd-worker.\n"
    with_model = agent_md("odd-explore", "haiku")
    assert apply_agent_model(with_model, "sonnet") == with_model.replace("model: haiku", "model: sonnet")
    assert apply_agent_model(with_model, "haiku") == with_model
    crlf = "---\r\nname: x\r\nmodel: haiku\r\n---\r\nbody\r\n"
    assert apply_agent_model(crlf, "opus") == "---\r\nname: x\r\nmodel: opus\r\n---\r\nbody\r\n"
    with pytest.raises(Exception, match="no frontmatter"):
        apply_agent_model("no frontmatter", "opus")


def test_write_profile_state_persists_through_the_profiles_api(tmp_path):
    paths = make_home(tmp_path).paths
    opts = StateOptions(data_dir=paths.data_dir)
    write_profile_state(paths.data_dir, default_selection("economy"))
    assert read_profile(opts).active == "economy"
    assert read_profile(opts).routing["odd-verify"].model == PRESETS["economy"]["odd-verify"].model
    custom = build_selection("balanced", {"odd-worker": "opus", "odd-explore": "sonnet"})
    write_profile_state(paths.data_dir, custom)
    p = read_profile(opts)
    assert p.active == "custom"
    assert p.routing["odd-worker"].model == "opus"
    assert p.routing["odd-worker"].effort == "medium"
    assert p.routing["odd-review-risk"].model == "opus"
    assert read_selection(paths.data_dir) == custom
    line = profile_context_line(opts)
    assert "Model profile: custom" in line and "odd-worker=opus" in line and "odd-explore=sonnet" in line
    write_profile_state(paths.data_dir, default_selection())
    assert read_profile(opts).active == "balanced"
    assert read_selection(paths.data_dir) == default_selection()


def test_role_coverage_reports_roles_without_an_agent_file_and_unrouted_agent_files():
    all_files = [f"{r}.md" for r in PROFILE_ROLES]
    assert role_coverage(all_files) == {"rolesWithoutAgentFile": ["review-refuter", "review-validator"], "unroutedAgentFiles": []}
    partial = role_coverage([*[f for f in all_files if f != "odd-jd-fix.md"], "extra.md"])
    assert partial["rolesWithoutAgentFile"] == ["odd-jd-fix", "review-refuter", "review-validator"]
    assert partial["unroutedAgentFiles"] == ["extra.md"]


def test_upgrading_from_a_payload_with_cards_leaves_no_cards_dir_and_exactly_the_four_rules(tmp_path):
    paths = make_home(tmp_path).paths
    selection = default_selection()
    old = make_source(tmp_path)
    put(old, "rules/odd-tracking.md", "old tracking\n")
    put(old, "rules/odd-legacy.md", "old rule\n")
    run_install(InstallOptions(paths=paths, source_root=old, version="1.0.0", selection=selection))
    # The current payload no longer ships cards, so simulate the previous release by adding the dir to the staged version.
    put(os.path.join(paths.versions_dir, "1.0.0"), "cards/delegation.md", "old card\n")
    assert os.path.exists(os.path.join(paths.current_link, "cards")), "precondition: old payload had cards"

    nxt = make_source(tmp_path)
    rules = ["odd-delegation.md", "odd-skills.md", "odd-tracking.md", "odd-verification.md"]
    for r in rules:
        put(nxt, f"rules/{r}", f"new {r}\n")
    run_install(InstallOptions(paths=paths, source_root=nxt, version="2.0.0", selection=selection))
    assert active_version(paths) == "2.0.0"
    assert not os.path.exists(os.path.join(paths.current_link, "cards"))
    assert sorted(os.listdir(os.path.join(paths.claude_dir, "rules"))) == rules
    assert read(os.path.join(paths.claude_dir, "rules", "odd-delegation.md")) == "new odd-delegation.md\n"

    run_uninstall(paths)
    assert not os.path.exists(os.path.join(paths.claude_dir, "rules", "odd-delegation.md"))


def test_apply_agent_effort_inserts_after_model_replaces_is_idempotent_leaves_other_bytes():
    with_model = "---\nname: odd-worker\nmodel: sonnet\nmaxTurns: 5\n---\n\nBody.\n"
    once = apply_agent_effort(with_model, "high")
    assert once == "---\nname: odd-worker\nmodel: sonnet\neffort: high\nmaxTurns: 5\n---\n\nBody.\n"
    assert apply_agent_effort(once, "high") == once
    assert apply_agent_effort(once, "low") == once.replace("effort: high", "effort: low")
    assert apply_agent_effort("---\nname: x\n---\nbody\n", "low") == "---\nname: x\neffort: low\n---\nbody\n"
    assert apply_agent_effort("---\r\nname: x\r\nmodel: opus\r\n---\r\nb\r\n", "max") == "---\r\nname: x\r\nmodel: opus\r\neffort: max\r\n---\r\nb\r\n"
    with pytest.raises(Exception, match="no frontmatter"):
        apply_agent_effort("no frontmatter", "low")


def test_restore_backup_backs_up_live_files_first_and_refreshes_manifest_hashes(tmp_path):
    paths = make_home(tmp_path).paths
    live = os.path.join(paths.claude_dir, "skills/a/SKILL.md")
    put(paths.claude_dir, "skills/a/SKILL.md", "original\n")
    d = backup_files(paths, [live])
    Path(live).write_text("edited\n")
    m = {"version": 1, "oddVersion": "1.0.0", "installedAt": "2026-01-01T00:00:00.000Z", "files": {"skills/a/SKILL.md": sha256("edited\n")}, "models": default_selection()}
    write_manifest(paths.manifest_path, m)
    restore_backup(paths, os.path.basename(d))
    assert read(live) == "original\n"
    assert read_manifest(paths.manifest_path)["files"]["skills/a/SKILL.md"] == sha256("original\n")
    newest = list_backups(paths)[-1]
    assert newest.id != os.path.basename(d)
    assert read(os.path.join(newest.dir, "skills/a/SKILL.md")) == "edited\n"


def test_restore_backup_leaves_untracked_paths_out_of_the_manifest(tmp_path):
    paths = make_home(tmp_path).paths
    live = os.path.join(paths.claude_dir, "skills/a/SKILL.md")
    put(paths.claude_dir, "skills/a/SKILL.md", "original\n")
    d = backup_files(paths, [live])
    write_manifest(paths.manifest_path, {"version": 1, "oddVersion": "1.0.0", "installedAt": "2026-01-01T00:00:00.000Z", "files": {}, "models": default_selection()})
    restore_backup(paths, os.path.basename(d))
    assert read_manifest(paths.manifest_path)["files"] == {}
