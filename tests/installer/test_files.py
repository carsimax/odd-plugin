"""Port of v9 installer/files.spec.ts (18 cases)."""
import json
import os
import re
from pathlib import Path

from installer.kit import make_home, make_source, put, read
from odd_claude.installer.backup import list_backups
from odd_claude.installer.files import apply_install_files, apply_uninstall_files, plan_install_files, plan_uninstall_files
from odd_claude.installer.manifest import read_manifest, sha256
from odd_claude.installer.models import apply_agent_effort, build_selection, default_selection, role_effort
from odd_claude.installer.payload import stage_payload
from odd_claude.installer.plan import InstallOptions, install_plan, run_install, run_uninstall, summarize_plan, uninstall_plan
from odd_claude.lib.profiles import PRESETS, PROFILE_ROLES, read_profile
from odd_claude.lib.state import StateOptions

AGENT_FILES = [f"agents/{r}.md" for r in sorted(PROFILE_ROLES)]


def setup(base):
    src = make_source(base)
    h = make_home(base)
    stage_payload(src, h.paths, "1.0.0")
    return src, h.paths


def opts(paths, src, selection, version="1.0.0"):
    return InstallOptions(paths=paths, source_root=src, version=version, selection=selection)


def installed_agent(plan, role):
    return next(x for x in plan.actions if x.rel == f"agents/{role}.md").content.decode()


def test_install_plan_targets_skills_agents_output_style_with_placeholders_and_models(tmp_path):
    _, paths = setup(tmp_path)
    plan = plan_install_files(paths, default_selection())
    by_rel = {a.rel: a for a in plan.actions}
    assert all(a.action == "create" for a in plan.actions)
    assert sorted(by_rel) == sorted([*AGENT_FILES, "output-styles/odd.md", "skills/odd-doctor/SKILL.md", "skills/odd-doctor/refs/extra.md"])
    assert by_rel["skills/odd-doctor/SKILL.md"].target == os.path.join(paths.claude_dir, "skills/odd-doctor/SKILL.md")
    assert by_rel["skills/odd-doctor/SKILL.md"].content.decode() == f'---\nname: odd-doctor\n---\nRun `node "{paths.current_link}/dist/cli/doctor.js" --data-dir "{paths.data_dir}"` for ${{CLAUDE_SESSION_ID}}\n'
    assert by_rel["output-styles/odd.md"].content.decode() == f"style at {paths.current_link}/support\n"
    assert "\nmodel: opus\n" in by_rel["agents/odd-verify.md"].content.decode()
    assert "\nmodel: haiku\n" in by_rel["agents/odd-explore.md"].content.decode()
    assert "\nmodel: sonnet\n" in by_rel["agents/odd-worker.md"].content.decode()
    assert plan.warnings == []
    assert not os.path.exists(paths.claude_dir), "planning writes nothing"


def test_agent_model_written_for_each_role_from_balanced_defaults_and_a_custom_override(tmp_path):
    _, paths = setup(tmp_path)
    for sel in [default_selection(), build_selection("balanced", {"odd-worker": "opus", "odd-explore": "sonnet"})]:
        plan = plan_install_files(paths, sel)
        for role, model in sel["roles"].items():
            assert re.search(rf"\nmodel: {model}\n", installed_agent(plan, role)), f"{role} -> {model}"


def test_agent_effort_written_next_to_model_for_each_non_haiku_role_idempotent(tmp_path):
    _, paths = setup(tmp_path)
    plan = plan_install_files(paths, default_selection())
    for role in PROFILE_ROLES:
        r = PRESETS["balanced"][role]
        if r.model == "haiku":
            continue
        text = installed_agent(plan, role)
        assert re.search(rf"\nmodel: {r.model}\neffort: {r.effort}\n", text), role
        assert apply_agent_effort(text, r.effort) == text, f"{role} idempotent"
    assert "\neffort: medium\n" in installed_agent(plan, "odd-worker")
    assert "\neffort: medium\n" in installed_agent(plan, "odd-verify")
    mx = plan_install_files(paths, build_selection("max"))
    assert "\nmodel: opus\neffort: high\n" in installed_agent(mx, "odd-worker")
    assert role_effort(build_selection("economy"), "odd-worker") == "low"
    assert role_effort(default_selection(), "unknown-role") is None


def test_agent_effort_haiku_never_carries_an_effort_line(tmp_path):
    _, paths = setup(tmp_path)
    balanced = installed_agent(plan_install_files(paths, default_selection()), "odd-explore")
    assert "\nmodel: haiku\n" in balanced
    assert not re.search(r"^effort:", balanced, re.M)
    economy = plan_install_files(paths, build_selection("economy"))
    for role in ["odd-explore", "odd-verify", "odd-review-readability", "odd-review-reliability", "odd-review-resilience", "odd-review-risk"]:
        text = installed_agent(economy, role)
        assert "\nmodel: haiku\n" in text, role
        assert not re.search(r"^effort:", text, re.M), role
    assert role_effort(build_selection("economy"), "odd-verify") is None
    assert role_effort(build_selection("balanced", {"odd-worker": "haiku"}), "odd-worker") is None


def test_agent_effort_install_without_effort_lines_upgrades_as_owned_updates_then_unchanged(tmp_path):
    _, paths = setup(tmp_path)
    sel = default_selection()
    old = plan_install_files(paths, sel)
    for a in old.actions:
        if a.rel.startswith("agents/"):
            a.content = re.sub(r"\neffort: [a-z]+\n", "\n", a.content.decode(), count=1).encode()
    apply_install_files(paths, old)
    up = [a for a in plan_install_files(paths, sel).actions if a.rel.startswith("agents/")]
    for a in up:
        assert a.action == ("unchanged" if PRESETS["balanced"][a.rel[7:-3]].model == "haiku" else "update"), a.rel
    assert any(a.action == "update" for a in up)
    apply_install_files(paths, plan_install_files(paths, sel))
    assert {a.action for a in plan_install_files(paths, sel).actions if a.rel.startswith("agents/")} == {"unchanged"}


def test_agent_effort_after_run_install_every_non_haiku_role_carries_the_stored_profile_effort(tmp_path):
    for sel in [build_selection("economy"), build_selection("max"), build_selection("economy", {"odd-worker": "opus"})]:
        src, paths = setup(tmp_path)
        run_install(opts(paths, src, sel))
        profile = read_profile(StateOptions(data_dir=paths.data_dir))
        for role in PROFILE_ROLES:
            text = read(os.path.join(paths.claude_dir, "agents", f"{role}.md"))
            if sel["roles"][role] == "haiku":
                assert not re.search(r"^effort:", text, re.M), f"{sel['profile']} {role}"
            else:
                assert f"\nmodel: {sel['roles'][role]}\neffort: {profile.routing[role].effort}\n" in text, f"{sel['profile']} {role}"


def test_install_writes_files_manifest_profile_state_and_a_second_run_is_all_unchanged(tmp_path):
    src, paths = setup(tmp_path)
    sel = build_selection("economy")
    r = run_install(opts(paths, src, sel))
    assert len(r.written) == len(AGENT_FILES) + 3
    assert "model: haiku" in read(os.path.join(paths.claude_dir, "agents/odd-verify.md"))
    m = read_manifest(paths.manifest_path)
    assert m["oddVersion"] == "1.0.0"
    assert m["files"]["agents/odd-worker.md"] == sha256(Path(paths.claude_dir, "agents/odd-worker.md").read_bytes())
    assert m["models"] == sel
    assert read_profile(StateOptions(data_dir=paths.data_dir)).active == "economy"
    again = plan_install_files(paths, sel)
    assert all(a.action == "unchanged" for a in again.actions), [a.action for a in again.actions]
    r2 = apply_install_files(paths, again)
    assert (r2.written, r2.backup_dir) == ([], None)
    assert len(list_backups(paths)) == 0


def test_update_backs_up_the_previous_file_before_overwriting_and_the_backup_is_restorable(tmp_path):
    src, paths = setup(tmp_path)
    apply_install_files(paths, plan_install_files(paths, default_selection()))
    target = os.path.join(paths.claude_dir, "output-styles/odd.md")
    before = read(target)
    put(src, "output-styles/odd.md", "new style ${CLAUDE_PLUGIN_ROOT}\n")
    stage_payload(src, paths, "1.1.0")
    plan = plan_install_files(paths, default_selection())
    assert next(a for a in plan.actions if a.rel == "output-styles/odd.md").action == "update"
    r = apply_install_files(paths, plan)
    assert read(target) == f"new style {paths.current_link}\n"
    assert r.backup_dir
    assert read(os.path.join(r.backup_dir, "output-styles/odd.md")) == before
    assert read_manifest(paths.manifest_path)["oddVersion"] == "1.1.0"


def test_a_user_edited_file_is_a_conflict_never_overwritten_reported_kept_in_the_ledger(tmp_path):
    src, paths = setup(tmp_path)
    apply_install_files(paths, plan_install_files(paths, default_selection()))
    target = os.path.join(paths.claude_dir, "skills/odd-doctor/SKILL.md")
    original_hash = read_manifest(paths.manifest_path)["files"]["skills/odd-doctor/SKILL.md"]
    Path(target).write_text("my edits\n")
    put(src, "skills/odd-doctor/SKILL.md", "new upstream\n")
    stage_payload(src, paths, "1.1.0")
    plan = plan_install_files(paths, default_selection())
    c = next(a for a in plan.actions if a.rel == "skills/odd-doctor/SKILL.md")
    assert c.action == "conflict"
    assert "edited" in c.reason
    r = apply_install_files(paths, plan)
    assert read(target) == "my edits\n"
    assert r.conflicts == ["skills/odd-doctor/SKILL.md"]
    assert read_manifest(paths.manifest_path)["files"]["skills/odd-doctor/SKILL.md"] == original_hash


def test_a_foreign_file_at_a_target_path_is_a_conflict_never_overwritten_nor_adopted(tmp_path):
    _, paths = setup(tmp_path)
    put(paths.claude_dir, "agents/odd-worker.md", "someone else's agent\n")
    plan = plan_install_files(paths, default_selection())
    c = next(a for a in plan.actions if a.rel == "agents/odd-worker.md")
    assert c.action == "conflict"
    assert "not installed by odd-claude" in c.reason
    r = apply_install_files(paths, plan)
    assert read(os.path.join(paths.claude_dir, "agents/odd-worker.md")) == "someone else's agent\n"
    assert "agents/odd-worker.md" not in read_manifest(paths.manifest_path)["files"]
    assert len(r.written) == len(AGENT_FILES) + 2
    assert len(list_backups(paths)) == 0


def test_files_that_left_the_payload_are_removed_only_when_hash_matches_else_reported(tmp_path):
    src, paths = setup(tmp_path)
    apply_install_files(paths, plan_install_files(paths, default_selection()))
    extra = os.path.join(paths.claude_dir, "skills/odd-doctor/refs/extra.md")
    style = os.path.join(paths.claude_dir, "output-styles/odd.md")
    os.remove(os.path.join(src, "skills/odd-doctor/refs/extra.md"))
    os.remove(os.path.join(src, "output-styles/odd.md"))
    Path(style).write_text("edited style\n")
    stage_payload(src, paths, "1.1.0")
    plan = plan_install_files(paths, default_selection())
    assert next(a for a in plan.actions if a.rel == "skills/odd-doctor/refs/extra.md").action == "remove"
    assert next(a for a in plan.actions if a.rel == "output-styles/odd.md").action == "conflict"
    r = apply_install_files(paths, plan)
    assert not os.path.exists(extra)
    assert not os.path.exists(os.path.join(paths.claude_dir, "skills/odd-doctor/refs")), "emptied dir is removed"
    assert read(style) == "edited style\n"
    assert r.removed == ["skills/odd-doctor/refs/extra.md"]
    files = read_manifest(paths.manifest_path)["files"]
    assert "skills/odd-doctor/refs/extra.md" not in files
    assert files["output-styles/odd.md"]


def test_uninstall_removes_only_hash_matching_files_keeps_modified_data_backups_drops_current_versions(tmp_path):
    src, paths = setup(tmp_path)
    run_install(opts(paths, src, default_selection()))
    put(paths.claude_dir, "skills/mine/SKILL.md", "user skill\n")
    put(paths.data_dir, "persona.json", "{}")
    put(paths.backups_dir, "old/x.md", "b")
    Path(paths.claude_dir, "agents/odd-worker.md").write_text("edited\n")
    plan = plan_uninstall_files(paths)
    assert next(a for a in plan.actions if a.rel == "agents/odd-worker.md").action == "keep"
    r = run_uninstall(paths, purge=False)
    assert r.kept == ["agents/odd-worker.md"]
    assert len(r.removed) == len(AGENT_FILES) + 2
    assert read(os.path.join(paths.claude_dir, "agents/odd-worker.md")) == "edited\n"
    assert read(os.path.join(paths.claude_dir, "skills/mine/SKILL.md")) == "user skill\n"
    assert not os.path.exists(os.path.join(paths.claude_dir, "skills/odd-doctor"))
    assert not os.path.lexists(paths.current_link)
    assert not os.path.exists(paths.versions_dir)
    assert os.path.exists(os.path.join(paths.data_dir, "persona.json"))
    assert os.path.exists(os.path.join(paths.backups_dir, "old/x.md"))
    assert list(read_manifest(paths.manifest_path)["files"]) == ["agents/odd-worker.md"], "modified file stays in the ledger"


def test_uninstall_with_nothing_modified_removes_the_ledger_purge_also_removes_data_and_backups(tmp_path):
    src, paths = setup(tmp_path)
    run_install(opts(paths, src, default_selection()))
    put(paths.backups_dir, "old/x.md", "b")
    r = run_uninstall(paths, purge=True)
    assert r.kept == []
    assert os.listdir(paths.claude_dir) == [], "only files we wrote were there, so the dirs we created are gone"
    assert not os.path.exists(paths.manifest_path)
    assert not os.path.exists(paths.data_dir)
    assert not os.path.exists(paths.backups_dir)
    assert not os.path.exists(paths.odd_home)


def test_uninstall_without_a_manifest_removes_nothing_under_the_claude_dir(tmp_path):
    paths = make_home(tmp_path).paths
    put(paths.claude_dir, "agents/odd-worker.md", "foreign\n")
    r = run_uninstall(paths, purge=False)
    assert (r.removed, r.kept) == ([], [])
    assert read(os.path.join(paths.claude_dir, "agents/odd-worker.md")) == "foreign\n"


def test_dry_run_plans_install_and_uninstall_as_serializable_actions_and_writes_nothing(tmp_path):
    src = make_source(tmp_path)
    h = make_home(tmp_path)
    plan = install_plan(opts(h.paths, src, build_selection("max")))
    assert json.loads(json.dumps(plan.actions)) == plan.actions
    assert any(a["area"] == "payload" and a["action"] == "create" for a in plan.actions)
    assert any(a["area"] == "profile" and a["action"] == "create" and "max" in a.get("detail", "") for a in plan.actions)
    assert len([a for a in plan.actions if a["area"] == "file" and a["action"] == "create"]) == len(AGENT_FILES) + 3
    assert any(a["area"] == "manifest" for a in plan.actions)
    assert f"file: {len(AGENT_FILES) + 3} create" in summarize_plan(plan)
    assert os.listdir(h.home) == [], "nothing written under the home"
    un = uninstall_plan(h.paths, purge=True)
    assert json.loads(json.dumps(un.actions)) == un.actions
    assert os.listdir(h.home) == []


def test_dry_run_after_an_install_reports_everything_unchanged_and_writes_nothing(tmp_path):
    src, paths = setup(tmp_path)
    run_install(opts(paths, src, default_selection()))
    link = os.readlink(paths.current_link)
    plan = install_plan(opts(paths, src, default_selection()))
    assert all(a["action"] == "unchanged" for a in plan.actions if a["area"] != "manifest"), plan.actions
    assert os.readlink(paths.current_link) == link
    assert list_backups(paths) == []


def test_workflows_top_level_js_planned_foreign_files_kept_uninstall_follows_manifest(tmp_path):
    src = make_source(tmp_path)
    put(src, "workflows/odd-4r-review.js", "export const meta = { name: 'odd-4r-review', description: 'd' };\n")
    put(src, "workflows/nested/skip.js", "// not top level\n")
    put(src, "workflows/notes.md", "not a workflow\n")
    h = make_home(tmp_path)
    stage_payload(src, h.paths, "1.0.0")
    plan = plan_install_files(h.paths, default_selection())
    wf = [a for a in plan.actions if a.rel.startswith("workflows/")]
    assert [a.rel for a in wf] == ["workflows/odd-4r-review.js"]
    assert wf[0].target == os.path.join(h.paths.claude_dir, "workflows/odd-4r-review.js")
    assert wf[0].action == "create"
    put(h.paths.claude_dir, "workflows/mine.js", "// mine\n")
    apply_install_files(h.paths, plan)
    assert os.path.exists(os.path.join(h.paths.claude_dir, "workflows/odd-4r-review.js"))
    assert "workflows/mine.js" not in read_manifest(h.paths.manifest_path)["files"]
    apply_uninstall_files(h.paths)
    assert not os.path.exists(os.path.join(h.paths.claude_dir, "workflows/odd-4r-review.js"))
    assert read(os.path.join(h.paths.claude_dir, "workflows/mine.js")) == "// mine\n"


def test_workflows_a_payload_change_updates_a_user_edit_conflicts_and_is_kept(tmp_path):
    src = make_source(tmp_path)
    put(src, "workflows/odd-4r-review.js", "// v1\n")
    h = make_home(tmp_path)
    stage_payload(src, h.paths, "1.0.0")
    apply_install_files(h.paths, plan_install_files(h.paths, default_selection()))
    target = os.path.join(h.paths.claude_dir, "workflows/odd-4r-review.js")
    put(src, "workflows/odd-4r-review.js", "// v2\n")
    stage_payload(src, h.paths, "1.0.1")
    up = next(a for a in plan_install_files(h.paths, default_selection()).actions if a.rel == "workflows/odd-4r-review.js")
    assert up.action == "update"
    apply_install_files(h.paths, plan_install_files(h.paths, default_selection()))
    assert read(target) == "// v2\n"
    Path(target).write_text("// v2\n// user edit\n")
    put(src, "workflows/odd-4r-review.js", "// v3\n")
    stage_payload(src, h.paths, "1.0.2")
    plan = plan_install_files(h.paths, default_selection())
    assert next(a for a in plan.actions if a.rel == "workflows/odd-4r-review.js").action == "conflict"
    apply_install_files(h.paths, plan)
    assert read(target) == "// v2\n// user edit\n"


def test_backup_and_restore_keep_file_mode(tmp_path):
    from odd_claude.installer.backup import backup_files, restore_backup

    paths = make_home(tmp_path).paths
    md = os.path.join(paths.claude_dir, "CLAUDE.md")
    put(paths.claude_dir, "CLAUDE.md", "secret\n", 0o600)
    d = backup_files(paths, [md])
    assert os.stat(os.path.join(d, "CLAUDE.md")).st_mode & 0o777 == 0o600
    os.chmod(md, 0o644)
    Path(md).write_text("edited\n")
    restore_backup(paths, os.path.basename(d))
    assert read(md) == "secret\n"
    assert os.stat(md).st_mode & 0o777 == 0o600


def test_a_retired_agent_owned_by_the_manifest_is_removed_on_update(tmp_path):
    src, paths = setup(tmp_path)
    retired = "agents/" + "odd-plan" + "-check.md"  # a role dropped from the payload after it was installed
    put(src, retired, "---\nname: retired\n---\nx\n")
    stage_payload(src, paths, "1.0.0")
    run_install(opts(paths, src, default_selection()))
    assert os.path.exists(os.path.join(paths.claude_dir, retired))
    os.remove(os.path.join(src, retired))
    stage_payload(src, paths, "1.1.0")
    r = run_install(opts(paths, src, default_selection(), "1.1.0"))
    assert retired in r.removed
    assert not os.path.exists(os.path.join(paths.claude_dir, retired))
