"""Port of v9 installer/claude-md.spec.ts (21 cases)."""
import json
import os
from types import SimpleNamespace

import pytest

from installer.kit import make_home, make_source, put, read
from odd_claude.installer.backup import list_backups
from odd_claude.installer.claude_md import parse_blocks, read_desired_blocks
from odd_claude.installer.files import plan_install_files
from odd_claude.installer.manifest import read_manifest, sha256
from odd_claude.installer.models import default_selection
from odd_claude.installer.plan import InstallOptions, install_plan, run_install, run_uninstall, summarize_plan, uninstall_plan

SEL = default_selection()


def open_(i):
    return f"<!-- odd-claude:{i} -->"


def close(i):
    return f"<!-- /odd-claude:{i} -->"


def blk(i, text, eol="\n"):
    return f"{open_(i)}{eol}{text}{eol}{close(i)}"


def wr(p, text):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(text.encode())


def setup(base, blocks=None):
    blocks = {"10-core.md": "Core text ${CLAUDE_PLUGIN_ROOT}\n", "20-style.md": "Style text\n"} if blocks is None else blocks
    src = make_source(base)
    for n, t in blocks.items():
        put(src, f"claude-md/{n}", t)
    h = make_home(base)
    md = os.path.join(h.paths.claude_dir, "CLAUDE.md")
    return SimpleNamespace(src=src, paths=h.paths, md=md, install=lambda: run_install(InstallOptions(paths=h.paths, source_root=src, version="1.0.0", selection=SEL)))


def dry(paths, src):
    return install_plan(InstallOptions(paths=paths, source_root=src, version="1.0.0", selection=SEL))


def test_block_ids_come_from_filenames_without_md_and_numeric_prefix_ordered_by_filename(tmp_path):
    src = make_source(tmp_path)
    put(src, "claude-md/20-b.md", "B\r\n")
    put(src, "claude-md/10-a-x.md", "A\n\n")
    put(src, "claude-md/zeta.md", "Z")
    put(src, "claude-md/.gitkeep", "")
    put(src, "claude-md/notes.txt", "ignored")
    assert read_desired_blocks(src, lambda s: s) == [{"id": "a-x", "text": "A"}, {"id": "b", "text": "B"}, {"id": "zeta", "text": "Z"}]
    put(src, "claude-md/30-zeta.md", "dup")
    with pytest.raises(Exception, match="duplicate block id zeta"):
        read_desired_blocks(src, lambda s: s)


def test_a_payload_without_claude_md_or_rules_installs_as_before(tmp_path):
    s = setup(tmp_path, {})
    r = s.install()
    assert not os.path.exists(s.md)
    assert not os.path.exists(os.path.join(s.paths.claude_dir, "rules"))
    assert "blocks" not in read_manifest(s.paths.manifest_path)
    assert r.conflicts == []


def test_install_creates_claude_md_with_blocks_in_order_placeholders_resolved_ledger_hashes_recorded(tmp_path):
    s = setup(tmp_path)
    r = s.install()
    assert read(s.md) == f"{blk('core', f'Core text {s.paths.current_link}')}\n\n{blk('style', 'Style text')}\n"
    assert "CLAUDE.md#core" in r.written and "CLAUDE.md#style" in r.written
    assert read_manifest(s.paths.manifest_path)["blocks"] == {"core": sha256(f"Core text {s.paths.current_link}"), "style": sha256("Style text")}


def test_install_appends_to_a_user_file_and_keeps_the_user_text_byte_for_byte_in_the_files_line_ending(tmp_path):
    s = setup(tmp_path)
    user = "# Mine\r\nkeep  me\t\n\nno trailing newline"
    wr(s.md, user)
    s.install()
    after = read(s.md)
    assert after.startswith(user + "\r\n\r\n" + open_("core")), repr(after)
    assert f"{open_('core')}\r\nCore text" in after, "CRLF file gets CRLF blocks"
    appended = after[len(user):]
    assert len(appended.split("\r\n")) == len(appended.split("\n")), "appended text has no bare LF"
    assert len(list_backups(s.paths)) == 1, "the existing file was backed up before the append"


def test_install_over_an_existing_claude_md_backs_it_up_first(tmp_path):
    s = setup(tmp_path)
    wr(s.md, "user\n")
    r = s.install()
    assert r.backup_dir
    assert read(os.path.join(r.backup_dir, "CLAUDE.md")) == "user\n"


def test_second_install_is_unchanged_file_untouched_no_backup_plan_says_unchanged(tmp_path):
    s = setup(tmp_path)
    s.install()
    before = read(s.md)
    plan = plan_install_files(s.paths, SEL)
    assert [b["action"] for b in plan.blocks] == ["unchanged", "unchanged"]
    r = s.install()
    assert read(s.md) == before
    assert ([w for w in r.written if w.startswith("CLAUDE.md")], r.backup_dir) == ([], None)


def test_a_changed_block_source_updates_only_that_block_with_a_backup_leaving_user_text_around_it(tmp_path):
    s = setup(tmp_path)
    s.install()
    wr(s.md, f"top\n\n{read(s.md)}\nbottom\n")
    put(s.src, "claude-md/10-core.md", "Core v2\n")
    r = s.install()
    text = read(s.md)
    assert blk("core", "Core v2") in text and text.endswith("\nbottom\n") and text.startswith("top\n\n")
    assert r.backup_dir and "Core text" in read(os.path.join(r.backup_dir, "CLAUDE.md"))
    assert read_manifest(s.paths.manifest_path)["blocks"]["core"] == sha256("Core v2")


def test_an_edited_block_is_a_conflict_kept_reported_ledger_keeps_the_old_hash(tmp_path):
    s = setup(tmp_path)
    s.install()
    old_hash = read_manifest(s.paths.manifest_path)["blocks"]["core"]
    wr(s.md, read(s.md).replace("Core text", "My edit of core text"))
    put(s.src, "claude-md/10-core.md", "Core v2\n")
    plan = dry(s.paths, s.src)
    assert any(a["action"] == "conflict" and a["path"].endswith("CLAUDE.md#core") for a in plan.actions)
    assert "CLAUDE.md#core (block was edited since odd-claude installed it)" in summarize_plan(plan)
    r = s.install()
    assert r.conflicts == ["CLAUDE.md#core"]
    assert "My edit of core text" in read(s.md) and "Core v2" not in read(s.md)
    assert read_manifest(s.paths.manifest_path)["blocks"]["core"] == old_hash


def test_a_foreign_block_with_a_shipped_id_is_a_conflict_not_overwritten(tmp_path):
    s = setup(tmp_path)
    mine = f"{blk('core', 'hand written')}\n"
    wr(s.md, mine)
    r = s.install()
    assert "CLAUDE.md#core" in r.conflicts
    assert read(s.md).startswith(mine)
    assert blk("style", "Style text") in read(s.md)


@pytest.mark.parametrize("edited", [False, True])
def test_a_block_no_longer_shipped_is_removed_when_unedited_and_kept_as_a_conflict_when_edited(tmp_path, edited):
    s = setup(tmp_path)
    s.install()
    if edited:
        wr(s.md, read(s.md).replace("Style text", "Style mine"))
    wr(s.md, f"user\n\n{read(s.md)}")
    os.remove(os.path.join(s.src, "claude-md/20-style.md"))
    r = s.install()
    if edited:
        assert r.conflicts == ["CLAUDE.md#style"]
        assert "Style mine" in read(s.md)
        assert read_manifest(s.paths.manifest_path)["blocks"]["style"]
    else:
        assert r.removed == ["CLAUDE.md#style"]
        assert "odd-claude:style" not in read(s.md) and read(s.md).startswith("user\n\n")
        assert "style" not in read_manifest(s.paths.manifest_path)["blocks"]


@pytest.mark.parametrize("bad", [
    f"{blk('core', 'a')}\n{blk('core', 'b')}\n",
    f"{close('core')}\n",
    f"{open_('other')}\nno close\n",
    f"{open_('other')}\n{open_('core')}\n{close('core')}\n{close('other')}\n",
])
def test_malformed_markers_make_every_block_a_conflict_and_the_file_is_not_touched(tmp_path, bad):
    s = setup(tmp_path)
    wr(s.md, bad)
    r = s.install()
    assert [c for c in r.conflicts if c.startswith("CLAUDE.md")] == ["CLAUDE.md#core", "CLAUDE.md#style"]
    assert read(s.md) == bad
    assert parse_blocks(bad).malformed


def test_uninstall_removes_owned_unedited_blocks_keeps_edited_ones_and_user_text_keeps_the_ledger_for_them(tmp_path):
    s = setup(tmp_path)
    wr(s.md, "# Mine\n")
    s.install()
    wr(s.md, read(s.md).replace("Style text", "Style mine") + "tail\n")
    plan = uninstall_plan(s.paths)
    assert any(a["action"] == "remove" and a["path"] == f"{s.md}#core" for a in plan.actions)
    assert any(a["action"] == "keep" and a["path"] == f"{s.md}#style" for a in plan.actions)
    r = run_uninstall(s.paths)
    assert [x for x in r.removed if x.startswith("CLAUDE.md")] == ["CLAUDE.md#core"]
    assert [x for x in r.kept if x.startswith("CLAUDE.md")] == ["CLAUDE.md#style"]
    text = read(s.md)
    assert text.startswith("# Mine\n") and text.endswith("tail\n") and "Style mine" in text and "Core text" not in text
    assert read_manifest(s.paths.manifest_path)["blocks"] == {"style": sha256("Style text")}


def test_uninstall_restores_the_user_file_and_deletes_claude_md_only_when_nothing_but_whitespace_remains(tmp_path):
    a = setup(tmp_path)
    a.install()
    run_uninstall(a.paths)
    assert not os.path.exists(a.md)
    assert not os.path.exists(a.paths.manifest_path)
    b = setup(tmp_path)
    wr(b.md, "# Mine\n")
    b.install()
    run_uninstall(b.paths)
    assert read(b.md) == "# Mine\n"


def test_old_manifest_without_blocks_still_loads_and_installs_blocks(tmp_path):
    s = setup(tmp_path)
    s.install()
    old = {k: v for k, v in read_manifest(s.paths.manifest_path).items() if k != "blocks"}
    wr(s.paths.manifest_path, json.dumps(old))
    assert "blocks" not in read_manifest(s.paths.manifest_path)
    wr(s.md, "")
    r = s.install()
    assert "CLAUDE.md#core" in r.written
    assert read_manifest(s.paths.manifest_path)["blocks"]["core"]
    assert len(dry(s.paths, setup(tmp_path).src).actions) > 0


def test_rules_install_as_whole_files_with_placeholders_and_obey_the_ledger(tmp_path):
    s = setup(tmp_path, {})
    put(s.src, "rules/odd-a.md", '---\npaths:\n  - "odd/**"\n---\nsee ${CLAUDE_PLUGIN_ROOT}/support\n')
    put(s.src, "rules/sub/odd-b.md", "b\n")
    put(s.src, "rules/.gitkeep", "")
    target = os.path.join(s.paths.claude_dir, "rules/odd-a.md")
    r = s.install()
    assert "rules/odd-a.md" in r.written and "rules/sub/odd-b.md" in r.written
    assert not os.path.exists(os.path.join(s.paths.claude_dir, "rules/.gitkeep"))
    assert f"see {s.paths.current_link}/support" in read(target)
    put(s.src, "rules/odd-a.md", "v2\n")
    put(s.src, "rules/sub/odd-b.md", "b2\n")
    wr(os.path.join(s.paths.claude_dir, "rules/sub/odd-b.md"), "mine\n")
    r2 = s.install()
    assert read(target) == "v2\n"
    assert r2.backup_dir and "see " in read(os.path.join(r2.backup_dir, "rules/odd-a.md"))
    assert r2.conflicts == ["rules/sub/odd-b.md"]
    assert read(os.path.join(s.paths.claude_dir, "rules/sub/odd-b.md")) == "mine\n"
    u = run_uninstall(s.paths)
    assert "rules/odd-a.md" in u.removed
    assert u.kept == ["rules/sub/odd-b.md"]
    assert not os.path.exists(target)


@pytest.mark.parametrize("fence", ["```", "~~~", "````"])
def test_markers_inside_fenced_code_blocks_are_user_text_example_marker_does_not_block_installs(tmp_path, fence):
    s = setup(tmp_path)
    user = f"# Mine\n\n{fence}md\n{open_('example')}\n{fence}\n"
    wr(s.md, user)
    r = s.install()
    assert [c for c in r.conflicts if c.startswith("CLAUDE.md")] == [], fence
    assert "CLAUDE.md#core" in r.written and "CLAUDE.md#style" in r.written
    assert read(s.md).startswith(user)


def test_a_closed_pair_for_a_real_id_inside_a_fence_is_not_a_block_an_unclosed_fence_hides_nothing():
    fenced = f"```\n{blk('identity', 'x')}\n```\n"
    assert len(parse_blocks(fenced).blocks) == 0
    assert parse_blocks(fenced).malformed is None
    unclosed = f"~~~\n{blk('identity', 'x')}\n"
    assert len(parse_blocks(unclosed).blocks) == 1
    real = f"{fenced}{blk('identity', 'y')}\n"
    assert list(parse_blocks(real).blocks) == ["identity"]
    # a shorter or different-char fence does not close
    assert parse_blocks(f"````\n```\n{open_('a')}\n````\n").malformed is None
    assert parse_blocks(f"```\n~~~\n{open_('a')}\n```\n").malformed is None


def test_malformed_markers_outside_a_fence_report_a_malformed_markers_warning_and_conflict_reason(tmp_path):
    s = setup(tmp_path)
    wr(s.md, f"```\n{open_('ex')}\n```\n{close('core')}\n")
    r = s.install()
    assert [c for c in r.conflicts if c.startswith("CLAUDE.md")] == ["CLAUDE.md#core", "CLAUDE.md#style"]
    assert any("CLAUDE.md has malformed odd-claude markers" in w for w in r.warnings), "|".join(r.warnings)
    assert "CLAUDE.md has malformed odd-claude markers" in summarize_plan(dry(s.paths, setup(tmp_path).src))


@pytest.mark.parametrize("user", ["# Mine\nno newline", "# Mine\r\nno newline", "x"])
def test_a_user_file_without_a_final_newline_round_trips_install_uninstall_byte_for_byte(tmp_path, user):
    s = setup(tmp_path)
    wr(s.md, user)
    s.install()
    assert open_("core") in read(s.md)
    run_uninstall(s.paths)
    assert read(s.md) == user, repr(user)


def test_an_unclosed_fence_does_not_hide_installed_blocks_reinstall_is_unchanged_file_does_not_grow(tmp_path):
    s = setup(tmp_path)
    wr(s.md, "# user\n")
    s.install()
    wr(s.md, "```\nunclosed\n" + read(s.md))
    before = read(s.md)
    s.install()
    s.install()
    assert read(s.md) == before


def test_a_shipped_id_whose_markers_sit_only_inside_a_closed_fence_is_a_conflict_never_created(tmp_path):
    s = setup(tmp_path)
    wr(s.md, f"```\n{blk('core', 'x')}\n```\n")
    r = s.install()
    assert "CLAUDE.md#core" in r.conflicts
    assert len(read(s.md).split(open_("core"))) == 2
