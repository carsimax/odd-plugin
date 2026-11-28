"""Differential test: Python lib/skill_registry.py against the compiled v9 lib/skill-registry.js: same results and byte-identical files
(registry, cache, `.atl/.gitignore`); a registry written by one implementation is recognised as fresh by the other."""
import dataclasses
import json
import os
import shutil
import subprocess

import pytest

from odd_claude.lib import skill_registry as sr

from .v9_oracle import DIST, needs_v9, v9, v9_many

pytestmark = needs_v9

_NODE = "const [url, payload] = process.argv.slice(1); const m = await import(url); const out = JSON.parse(payload).map((c) => { %s }); process.stdout.write(JSON.stringify(out));"


def node(body, cases):
    r = subprocess.run(["node", "--input-type=module", "-e", _NODE % body, (DIST / "lib" / "skill-registry.js").as_uri(), json.dumps(cases)],
                       capture_output=True, text=True, check=True, timeout=120)
    return json.loads(r.stdout)


FM = [
    "no frontmatter", "", "---\n", "---\nname: x\n---", "---\nname: x\ndescription: >-\n  a\n  b\ndisable-model-invocation: true\n---\nbody",
    "---\r\nname: crlf\r\ndescription: \"quoted | pipe\"\r\n---\r\n", "---\rname: cr\r---\r", "---\nname: 'single'\ndescription: '\n---\n", "---\nname: \"\"\n---\n",
    "---\nname: x\ndescription: |\n  l1\n\tl2\n  \n  l3\nname2: y\n---\n", "---\nname: a\nname: b\n---\n", "---\n  name: indented\nname:novalue\nname:\n---\n",
    "---\nname: a b\n---\n", "---\nnáme: x\nname: é\ndescription:  pad \n---\n", "---\nname: x\n---\n---\nname: y\n---", "---\nname: x\n--- \n",
    "---\ndescription: >\n---\n", "---\ndescription: >-\n\n  after blank\n---\n", "---\ndisable-model-invocation: True\n---", "---\ndisable-model-invocation: true \n---",
    "---\nunknown-key: 1\nsome_key: 2\n---", "---\nname: \"a\"b\"\n---", "---\nname: \"\n---", "---\nname: x\ndescription:\n  indented but plain\n---\n", "﻿---\nname: bom\n---",
]


def test_parse_frontmatter():
    assert [sr.parse_frontmatter(s) for s in FM] == v9_many("skill-registry", "parseFrontmatter", [[s] for s in FM])


def skill(root, d, fm):
    os.makedirs(os.path.join(root, d), exist_ok=True)
    with open(os.path.join(root, d, "SKILL.md"), "w", encoding="utf-8") as f:
        f.write(f"---\n{fm}\n---\n\nbody\n")


def build(base):
    cwd, home, plug, plug2 = (os.path.join(base, n) for n in ("proj", "home", "plug", "plug2"))
    os.makedirs(cwd)
    os.makedirs(home)
    skill(os.path.join(cwd, "skills"), "alpha", 'name: alpha\ndescription: "Trigger: alpha things. Project one."')
    skill(os.path.join(cwd, ".claude", "skills"), "beta", "name: beta\ndescription: >-\n  Trigger: beta\n  folded   text x")
    skill(os.path.join(cwd, ".github", "skills"), "no-name", "description: falls back to the dir name")
    skill(os.path.join(cwd, ".agents", "skills"), "ünï", "name: ünï\ndescription: unicode | a|b\nx: y")
    skill(os.path.join(cwd, ".agents", "skills"), "Zeta", "name: Zeta\ndescription: upper")
    skill(os.path.join(cwd, ".agents", "skills"), "\U0001f600", "name: \U0001f600\ndescription: astral")
    skill(os.path.join(cwd, ".agents", "skills"), "～", "name: ～\ndescription: bmp high")
    skill(os.path.join(home, ".claude", "skills"), "alpha", "name: alpha\ndescription: User alpha")
    skill(os.path.join(home, ".claude", "skills"), "gamma", "name: gamma\ndescription: User gamma | pipe")
    skill(os.path.join(home, ".claude", "skills"), "sdd-init", "name: sdd-init\ndescription: skipped")
    skill(os.path.join(home, ".claude", "skills"), "hidden", "name: hidden\ndescription: nope\ndisable-model-invocation: true")
    skill(os.path.join(home, ".claude", "skills"), ".dot", "name: dot\ndescription: dot dir")
    skill(os.path.join(home, ".claude", "skills"), "empty-desc", "name: empty-desc")
    skill(os.path.join(plug, "skills"), "delta", "name: delta\ndescription: Plugin delta")
    skill(os.path.join(plug, "skills"), "skill-registry", "name: skill-registry\ndescription: self")
    skill(os.path.join(plug2, "skills"), "alpha", "name: alpha\ndescription: plugin alpha")
    skill(os.path.join(plug2, "skills"), "delta", "name: delta\ndescription: other plugin delta")
    os.makedirs(os.path.join(cwd, "skills", "not-a-skill"))
    open(os.path.join(cwd, "skills", "stray.txt"), "w").write("x")
    plugins = [{"name": "odd-claude", "root": plug}, {"name": "other", "root": plug2}, {"name": "odd-claude", "root": plug}]
    return cwd, home, plugins


def py_deps(cwd, home, plugins, **kw):
    return sr.RefreshDeps(cwd=cwd, home=home, plugins=[sr.PluginRoot(p["name"], p["root"]) for p in plugins], env=kw.pop("env", {}),
                          git_tracked=kw.pop("git_tracked", lambda c, t: []), **kw)


def res(r):
    return {"status": r.status, "reason": r.reason, "skillCount": r.skill_count, "registryPath": r.registry_path, **({"warning": r.warning} if r.warning else {})}


def js_refresh(cwd, home, plugins, env=None, git=None, force=None):
    body = """const d = {cwd: c.cwd, home: c.home, plugins: c.plugins, env: c.env, gitTracked: () => { if (c.git === 'throw') throw new Error('x'); return c.git; }};
      if (c.force !== null) d.force = c.force; return m.refreshRegistry(d);"""
    return node(body, [{"cwd": cwd, "home": home, "plugins": plugins, "env": env or {}, "git": [] if git is None else git, "force": force}])[0]


def files(cwd):
    out = {}
    for n in (".atl/skill-registry.md", ".atl/.skill-registry.cache.json", ".atl/.gitignore"):
        p = os.path.join(cwd, n)
        out[n] = open(p, "rb").read() if os.path.exists(p) else None
    return out


def test_scan_and_render(tmp_path):
    cwd, home, plugins = build(str(tmp_path))
    want = node("const r = m.scanSkills({cwd: c.cwd, home: c.home, plugins: c.plugins}); return {r, md: m.renderRegistry(c.cwd, r.sources, r.entries)};",
                [{"cwd": cwd, "home": home, "plugins": plugins}])[0]
    sources, entries = sr.scan_skills(py_deps(cwd, home, plugins))
    assert {"sources": sources, "entries": [dataclasses.asdict(e) for e in entries]} == want["r"]
    assert sr.render_registry(cwd, sources, entries) == want["md"]
    assert [e.name for e in entries][:3] == ["Zeta", "alpha", "beta"]


def test_render_basename_edge_cases():
    ents = [sr.SkillEntry("a|b", "/p/a\nb", "", "user")]
    args = [["/a/b", ["s"], [{"name": "a|b", "path": "/p/a\nb", "description": "", "scope": "user"}]], ["/", [], []], ["/a/b/", [], []], ["", [], []], ["rel", [], []]]
    want = v9_many("skill-registry", "renderRegistry", args)
    got = [sr.render_registry(a[0], a[1], ents if a[2] else []) for a in args]
    assert got == want


@pytest.mark.parametrize("scenario", [
    {}, {"force": True}, {"env": {"ODD_CLAUDE_NO_SKILL_REGISTRY": "1"}}, {"env": {"ODD_CLAUDE_NO_SKILL_REGISTRY": "1"}, "force": True},
    {"git": [".atl/skill-registry.md", ".atl/.gitignore"]}, {"git": [".atl/skill-registry.md"], "force": True}, {"git": "throw"}, {"git": "throw", "force": True},
    {"cwd": "home"}, {"cwd": "/"}, {"cwd": "missing"}, {"force": False},
])
def test_refresh_results_and_bytes_match(tmp_path, scenario):
    cwd, home, plugins = build(str(tmp_path))
    target = {"home": home, "/": "/", "missing": cwd + "/missing"}.get(scenario.get("cwd"), cwd)
    git = scenario.get("git", [])
    want = js_refresh(target, home, plugins, scenario.get("env"), git, scenario.get("force"))
    want_files = files(cwd)
    shutil.rmtree(os.path.join(cwd, ".atl"), ignore_errors=True)
    kw = {"env": scenario.get("env", {}), "git_tracked": (lambda c, t: (_ for _ in ()).throw(RuntimeError("x"))) if git == "throw" else (lambda c, t: git)}
    if "force" in scenario:
        kw["force"] = scenario["force"]
    got = res(sr.refresh_registry(py_deps(target, home, plugins, **kw)))
    assert got == want and files(cwd) == want_files


def test_cross_compatible_cache_each_side_recognises_the_others_files(tmp_path):
    cwd, home, plugins = build(str(tmp_path))
    assert js_refresh(cwd, home, plugins)["status"] == "written"
    r = res(sr.refresh_registry(py_deps(cwd, home, plugins)))
    assert (r["status"], r["reason"], r["skillCount"]) == ("unchanged", "fingerprint-unchanged", len(sr.scan_skills(py_deps(cwd, home, plugins))[1]))
    shutil.rmtree(os.path.join(cwd, ".atl"))
    assert sr.refresh_registry(py_deps(cwd, home, plugins)).status == "written"
    w = js_refresh(cwd, home, plugins)
    assert (w["status"], w["reason"]) == ("unchanged", "fingerprint-unchanged")
    p = os.path.join(cwd, "skills", "alpha", "SKILL.md")
    os.utime(p, ns=(os.stat(p).st_atime_ns, os.stat(p).st_mtime_ns + 5_000_000_123))
    a, b = js_refresh(cwd, home, plugins), res(sr.refresh_registry(py_deps(cwd, home, plugins)))
    assert (a["status"], a["reason"]) == ("unchanged", "bytes-identical") and (b["status"], b["reason"]) == ("unchanged", "fingerprint-unchanged")


@pytest.mark.parametrize("seed", ["foo", "foo\n", "# c\n*\n", "*", "*\nfoo\n", "", "\n\n", "a\r\n*\r\n", "café"])
def test_atl_gitignore_handling_matches(tmp_path, seed):
    cwd, home, plugins = build(str(tmp_path))
    os.makedirs(os.path.join(cwd, ".atl"))
    open(os.path.join(cwd, ".atl", ".gitignore"), "w", newline="").write(seed)
    js_refresh(cwd, home, plugins, force=True)
    want = files(cwd)
    os.unlink(os.path.join(cwd, ".atl", "skill-registry.md"))
    open(os.path.join(cwd, ".atl", ".gitignore"), "w", newline="").write(seed)
    sr.refresh_registry(py_deps(cwd, home, plugins, force=True))
    assert files(cwd) == want


def test_storage_unavailable_and_corrupt_cache(tmp_path):
    cwd, home, plugins = build(str(tmp_path))
    open(os.path.join(cwd, ".atl"), "w").write("file")
    want = js_refresh(cwd, home, plugins)
    assert res(sr.refresh_registry(py_deps(cwd, home, plugins))) == want and want["reason"] == "storage-unavailable"
    os.unlink(os.path.join(cwd, ".atl"))
    js_refresh(cwd, home, plugins)
    cache = os.path.join(cwd, ".atl", ".skill-registry.cache.json")
    for junk in ("{broken", "[]", "5", '"s"', "", '{"fingerprint":1}'):
        open(cache, "w").write(junk)
        a = js_refresh(cwd, home, plugins)
        open(cache, "w").write(junk)
        assert res(sr.refresh_registry(py_deps(cwd, home, plugins))) == a, junk


def test_peek_registry_and_git_tracked_and_plugin_roots(tmp_path):
    cwd, home, plugins = build(str(tmp_path))
    assert v9("skill-registry", "peekRegistry", cwd) is None and sr.peek_registry(cwd) is None
    js_refresh(cwd, home, plugins)
    assert sr.peek_registry(cwd) == v9("skill-registry", "peekRegistry", cwd)
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "a").write_text("x")
    subprocess.run(["git", "-C", str(repo), "add", "a"], check=True)
    cases = [[str(repo), ["a", "b"]], [str(repo), ["b"]], [str(tmp_path / "home"), ["a"]]]
    want = v9_many("skill-registry", "realGitTracked", cases)
    assert [sr.real_git_tracked(*c) for c in cases] == want
    h = tmp_path / "h"
    (h / ".claude" / "plugins").mkdir(parents=True)
    own = str(tmp_path / "own")
    for raw in (None, "null", "{", '{"plugins":{"foo@m":[{"installPath":"/p/foo"}],"self@m":[{"installPath":"%s/"}],"n@m":[],"b@m":[{"installPath":3}],"x":[{"installPath":"/p/x"}]}}' % own,
                '{"plugins":[]}', '{"plugins":{"a":"str"}}', "[]"):
        f = h / ".claude" / "plugins" / "installed_plugins.json"
        f.unlink(missing_ok=True)
        if raw is not None:
            f.write_text(raw)
        for env in ({"CLAUDE_PLUGIN_ROOT": own}, {}):
            want = v9("skill-registry", "realPluginRoots", env, str(h))
            assert [dataclasses.asdict(p) for p in sr.real_plugin_roots(env, str(h))] == want, (raw, env)
