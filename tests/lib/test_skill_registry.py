"""Port of v9 lib/skill-registry.spec.ts (9 library cases; the 10th is the CLI, Phase 5) plus helper and malformed-input cases."""
import json
import os
import re
import subprocess

import pytest

from odd_claude.lib.skill_registry import (
    PluginRoot, RefreshDeps, parse_frontmatter, peek_registry, real_git_tracked, real_plugin_roots, refresh_registry, render_registry, scan_skills,
)


def skill(root, dirname, fm):
    d = os.path.join(root, dirname)
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, "SKILL.md")
    with open(p, "w") as f:
        f.write(f"---\n{fm}\n---\n\nbody\n")
    return p


@pytest.fixture
def fx(tmp_path):
    base = str(tmp_path)
    cwd, home, plugin = (os.path.join(base, n) for n in ("proj", "home", "plug"))
    os.makedirs(cwd)
    os.makedirs(home)
    skill(os.path.join(cwd, "skills"), "alpha", 'name: alpha\ndescription: "Trigger: alpha things. Project one."')
    skill(os.path.join(cwd, ".claude", "skills"), "beta", "name: beta\ndescription: >-\n  Trigger: beta\n  folded text")
    skill(os.path.join(home, ".claude", "skills"), "alpha", "name: alpha\ndescription: User alpha")
    skill(os.path.join(home, ".claude", "skills"), "gamma", "name: gamma\ndescription: User gamma | pipe")
    skill(os.path.join(home, ".claude", "skills"), "sdd-init", "name: sdd-init\ndescription: skipped")
    skill(os.path.join(home, ".claude", "skills"), "hidden", "name: hidden\ndescription: nope\ndisable-model-invocation: true")
    skill(os.path.join(plugin, "skills"), "delta", "name: delta\ndescription: Plugin delta")
    skill(os.path.join(plugin, "skills"), "skill-registry", "name: skill-registry\ndescription: self")
    deps = RefreshDeps(cwd=cwd, home=home, plugins=[PluginRoot("odd-claude", plugin)], env={}, git_tracked=lambda c, t: [])
    return type("F", (), {"base": base, "cwd": cwd, "home": home, "plugin": plugin, "deps": deps})


def with_(deps, **kw):
    import dataclasses
    return dataclasses.replace(deps, **kw)


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def snap(p):
    s = os.stat(p)
    return (s.st_mtime_ns, s.st_ino, s.st_size)


def test_parse_frontmatter_quotes_folded_blocks_flags():
    assert parse_frontmatter('---\nname: x\ndescription: >-\n  a\n  b\ndisable-model-invocation: true\n---\nbody') == {"name": "x", "description": "a b", "disableModelInvocation": True}
    assert parse_frontmatter("no frontmatter") == {}
    assert parse_frontmatter("---\nname: 'q'\ndescription: \"d\"\nother: 1\n---\n") == {"name": "q", "description": "d"}
    assert parse_frontmatter("---\r\nname: crlf\r\n---\r\n") == {"name": "crlf"}
    assert parse_frontmatter("---\nname: never closed\n") == {}
    assert parse_frontmatter("---\ndisable-model-invocation: yes\n---") == {"disableModelInvocation": False}


def test_scan_project_beats_user_plugin_namespaced_excluded_dropped(fx):
    _, entries = scan_skills(fx.deps)
    assert [e.name for e in entries] == ["alpha", "beta", "gamma", "odd-claude:delta"]
    alpha = next(e for e in entries if e.name == "alpha")
    assert alpha.scope == "project" and re.search(r"proj/skills/alpha/SKILL\.md$", alpha.path)
    assert next(e for e in entries if e.name == "gamma").scope == "user"
    assert next(e for e in entries if e.name == "odd-claude:delta").scope == "plugin"


def test_render_rows_pipes_escaped_deterministic(fx):
    sources, entries = scan_skills(fx.deps)
    md = render_registry(fx.cwd, sources, entries)
    assert md.startswith("# Skill Registry — proj")
    assert re.search(r"\| `gamma` \| User gamma \\\| pipe \| user \| `.*gamma/SKILL\.md` \|", md)
    assert re.search(r"\| `beta` \| Trigger: beta folded text \| project \|", md)
    assert md == render_registry(fx.cwd, sources, entries)
    assert "## Loading protocol" not in md and "\n## Skills\n" in md and "Delegator use only" in md and "## Skills to load before work" in md
    assert sources == ["skills", ".claude/skills", "~/.claude/skills", "plugin odd-claude"]


def test_refresh_writes_registry_cache_gitignore_second_run_untouched(fx):
    first = refresh_registry(fx.deps)
    assert (first.status, first.skill_count) == ("written", 4)
    reg = os.path.join(fx.cwd, ".atl", "skill-registry.md")
    assert "`odd-claude:delta`" in read(reg)
    assert read(os.path.join(fx.cwd, ".atl", ".gitignore")) == "*\n"
    cache = json.loads(read(os.path.join(fx.cwd, ".atl", ".skill-registry.cache.json")))
    assert cache["schema"] == 1 and set(cache) == {"schema", "fingerprint", "registry_sha256"}
    os.utime(reg, (1, 1))
    before = snap(reg)
    second = refresh_registry(fx.deps)
    assert (second.status, second.reason, second.skill_count) == ("unchanged", "fingerprint-unchanged", 4)
    assert snap(reg) == before
    skill(os.path.join(fx.cwd, "skills"), "alpha", 'name: alpha\ndescription: "changed description"')
    assert refresh_registry(fx.deps).status == "written"
    assert "changed description" in read(reg)


def test_fingerprint_change_with_identical_bytes_does_not_rewrite(fx):
    refresh_registry(fx.deps)
    reg = os.path.join(fx.cwd, ".atl", "skill-registry.md")
    os.utime(reg, (1, 1))
    before = snap(reg)
    p = os.path.join(fx.cwd, "skills", "alpha", "SKILL.md")
    os.utime(p, (os.stat(p).st_atime, os.stat(p).st_mtime + 5))
    r = refresh_registry(fx.deps)
    assert (r.status, r.reason) == ("unchanged", "bytes-identical")
    assert snap(reg) == before


def test_opt_out_home_root_and_missing_cwd_skip_with_no_writes(fx):
    r = refresh_registry(with_(fx.deps, env={"ODD_CLAUDE_NO_SKILL_REGISTRY": "1"}))
    assert (r.status, r.reason, r.skill_count) == ("skipped", "opt-out", 0)
    assert not os.path.exists(os.path.join(fx.cwd, ".atl"))
    assert refresh_registry(with_(fx.deps, cwd=fx.home)).reason == "home-or-broad-directory"
    assert refresh_registry(with_(fx.deps, cwd="/")).reason == "home-or-broad-directory"
    assert refresh_registry(with_(fx.deps, cwd=os.path.join(fx.base, "missing"))).reason == "no-cwd"
    assert refresh_registry(with_(fx.deps, env={"ODD_CLAUDE_NO_SKILL_REGISTRY": "1"}, force=True)).status == "written"  # force beats opt-out


def test_git_tracked_targets_preserved_force_overrides_git_failure_fails_closed(fx):
    tracked = with_(fx.deps, git_tracked=lambda c, t: [".atl/skill-registry.md"])
    r = refresh_registry(tracked)
    assert (r.status, r.reason) == ("skipped", "tracked-target")
    assert "tracked targets: .atl/skill-registry.md" in (r.warning or "")
    assert not os.path.exists(os.path.join(fx.cwd, ".atl", "skill-registry.md"))
    assert refresh_registry(with_(tracked, force=True)).status == "written"

    def boom(c, t):
        raise RuntimeError("boom")

    broken = refresh_registry(with_(fx.deps, git_tracked=boom))
    assert broken.reason == "git-unavailable" and "cannot verify Git tracking" in broken.warning
    asked = []
    refresh_registry(with_(fx.deps, git_tracked=lambda c, t: asked.append((c, t)) or []))
    assert asked == [(fx.cwd, [".atl/skill-registry.md", ".atl/.skill-registry.cache.json", ".atl/.gitignore"])]


def test_atl_gitignore_keeps_trailing_star_appends_otherwise(fx):
    os.makedirs(os.path.join(fx.cwd, ".atl"))
    gi = os.path.join(fx.cwd, ".atl", ".gitignore")
    open(gi, "w").write("foo")
    refresh_registry(fx.deps)
    assert read(gi) == "foo\n*\n"
    refresh_registry(with_(fx.deps, force=True))
    assert read(gi) == "foo\n*\n"
    open(gi, "w").write("# c\n*\n\n")
    refresh_registry(with_(fx.deps, force=True))
    assert read(gi) == "# c\n*\n\n"


def test_empty_scan_writes_empty_registry(tmp_path):
    cwd = str(tmp_path / "p")
    os.makedirs(cwd)
    r = refresh_registry(RefreshDeps(cwd=cwd, home=str(tmp_path / "h"), plugins=[], env={}, git_tracked=lambda c, t: []))
    assert (r.status, r.skill_count) == ("written", 0)
    assert "## Sources scanned\n\n\nDelegator" in read(os.path.join(cwd, ".atl", "skill-registry.md"))


def test_unwritable_storage_is_skipped_with_code_corrupt_cache_rebuilt(fx):
    open(os.path.join(fx.cwd, ".atl"), "w").write("a file, not a dir")
    r = refresh_registry(fx.deps)
    assert (r.status, r.reason) == ("skipped", "storage-unavailable")
    assert r.warning == "Skill registry is unavailable: .atl/skill-registry.md is not writable (EEXIST)."
    os.unlink(os.path.join(fx.cwd, ".atl"))
    refresh_registry(fx.deps)
    cache = os.path.join(fx.cwd, ".atl", ".skill-registry.cache.json")
    for junk in ("{broken", "null", "[]", ""):
        open(cache, "w").write(junk)
        assert refresh_registry(fx.deps).status == "unchanged"  # rebuilt cache, registry bytes identical
        assert json.loads(read(cache))["schema"] == 1


def test_peek_registry_and_row_count(fx):
    assert peek_registry(fx.cwd) is None
    refresh_registry(fx.deps)
    assert peek_registry(fx.cwd) == {"registryPath": os.path.join(fx.cwd, ".atl", "skill-registry.md"), "skillCount": 4}


def test_real_git_tracked(tmp_path):
    d = str(tmp_path)
    assert real_git_tracked(d, ["a"]) == []  # not tracked (or not a repository)
    subprocess.run(["git", "init", "-q", d], check=True)
    open(os.path.join(d, "a"), "w").write("x")
    assert real_git_tracked(d, ["a"]) == []
    subprocess.run(["git", "-C", d, "add", "a"], check=True)
    assert real_git_tracked(d, ["a", "b"]) == ["a"]


def test_real_plugin_roots(tmp_path):
    home = str(tmp_path)
    own = os.path.join(home, "own")
    env = {"CLAUDE_PLUGIN_ROOT": own}
    assert real_plugin_roots(env, home) == [PluginRoot("odd-claude", own)]
    os.makedirs(os.path.join(home, ".claude", "plugins"))
    f = os.path.join(home, ".claude", "plugins", "installed_plugins.json")
    json.dump({"plugins": {"foo@mkt": [{"installPath": "/p/foo"}], "self@mkt": [{"installPath": own + "/"}], "bad@mkt": [{"installPath": 5}], "none@mkt": [], "s@mkt": "x"}}, open(f, "w"))
    assert real_plugin_roots(env, home) == [PluginRoot("odd-claude", own), PluginRoot("foo", "/p/foo")]
    open(f, "w").write("null")
    assert real_plugin_roots(env, home) == [PluginRoot("odd-claude", own)]


def test_real_plugin_roots_own_row_only_in_plugin_mode(tmp_path):
    home = str(tmp_path)
    assert real_plugin_roots({}, home) == []
    assert real_plugin_roots({"CLAUDE_PLUGIN_ROOT": ""}, home) == []
    assert real_plugin_roots({"CLAUDE_PLUGIN_ROOT": "/p/own"}, home) == [PluginRoot("odd-claude", "/p/own")]
