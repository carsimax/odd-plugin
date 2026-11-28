"""Differential test: Python lib/session_integrations.py against the compiled v9 lib/session-integrations.js on the same inputs."""
import itertools
import json
import os
import subprocess

from odd_claude.lib import session_integrations as si
from odd_claude.lib.skill_registry import RefreshDeps, refresh_registry

from .v9_oracle import DIST, needs_v9

pytestmark = needs_v9

_NODE = "const [url, payload] = process.argv.slice(1); const m = await import(url); const out = JSON.parse(payload).map((c) => { %s }); process.stdout.write(JSON.stringify(out));"


def node(body, cases, module="session-integrations"):
    r = subprocess.run(["node", "--input-type=module", "-e", _NODE % body, (DIST / "lib" / f"{module}.js").as_uri(), json.dumps(cases)],
                       capture_output=True, text=True, check=True, timeout=120)
    return json.loads(r.stdout)


def test_constants():
    got = node("return [m.WARMUP_STALE_MS, m.REGISTRY_STALE_MS];", [0])[0]
    assert got == [si.WARMUP_STALE_MS, si.REGISTRY_STALE_MS]


def test_run_session_integrations_matrix(tmp_path):
    base = str(tmp_path)
    cwd, home = os.path.join(base, "proj"), os.path.join(base, "home")
    os.makedirs(os.path.join(cwd, "skills", "one"))
    os.makedirs(home)
    open(os.path.join(cwd, "skills", "one", "SKILL.md"), "w").write("---\nname: one\ndescription: Trigger: one\n---\n")
    envs = [{}, {"ODD_CLAUDE_NO_SKILL_REGISTRY": "1"}, {"ODD_CLAUDE_NO_CODEGRAPH_WARMUP": "1"}, {"ODD_CLAUDE_CODEGRAPH_INIT": "1"}]
    cases = [{"env": e, "idx": i, "tr": t, "broad": b, "reg": r, "boom": bm, "cwd": cwd}
             for e, i, t, b, r, bm in itertools.product(envs, [True, False], [True, False], [True, False], [0, 1, 2], [None, "refresh", "warm", "both"])]
    body = """
      const launched = [], refreshed = [], logs = [];
      const d = {home: '/h', env: c.env, hasIndex: () => c.idx, isTrusted: () => c.tr, isBroadDir: () => c.broad, log: (x) => logs.push(x),
        launchWarmup: (p) => { launched.push(p); if (c.boom === 'warm' || c.boom === 'both') throw new Error('w boom'); },
        launchRegistryRefresh: (p) => { refreshed.push(p); if (c.boom === 'refresh' || c.boom === 'both') throw new Error('r boom'); }};
      return {r: m.runSessionIntegrations(c.cwd, d), launched, refreshed, logs};"""
    results = {}
    for reg in (0, 1, 2):
        if reg == 1:
            refresh_registry(RefreshDeps(cwd=cwd, home=home, plugins=[], env={}, git_tracked=lambda c, t: []))
        if reg == 2:
            os.makedirs(os.path.join(cwd, "skills", "two"))
            open(os.path.join(cwd, "skills", "two", "SKILL.md"), "w").write("---\nname: two\n---\n")
            refresh_registry(RefreshDeps(cwd=cwd, home=home, plugins=[], env={}, git_tracked=lambda c, t: [], force=True))
        sub = [c for c in cases if c["reg"] == reg]
        want = node(body, sub)
        got = []
        for c in sub:
            launched, refreshed, logs = [], [], []

            def mk(box, boom, c=c):
                def f(p):
                    box.append(p)
                    if c["boom"] in boom:
                        raise RuntimeError("w boom" if box is launched else "r boom")
                return f

            d = si.IntegrationDeps(home="/h", env=c["env"], has_index=lambda p, c=c: c["idx"], is_trusted=lambda p, c=c: c["tr"], is_broad_dir=lambda p, c=c: c["broad"],
                                   launch_warmup=mk(launched, ("warm", "both")), launch_registry_refresh=mk(refreshed, ("refresh", "both")), log=logs.append)
            got.append({"r": si.run_session_integrations(cwd, d), "launched": launched, "refreshed": refreshed, "logs": logs})
        assert got == want, reg
        results[reg] = [bool(g["r"]["extraLines"]) for g in got]
    assert any(results[0]) is False and any(results[1]) and any(results[2])  # registry lines appear only once a registry exists


def test_launch_locked_sequences_and_child_env(tmp_path):
    cwd = str(tmp_path / "proj")
    steps = [
        {"kind": "warm", "now": 1000, "alive": True}, {"kind": "warm", "now": 1500, "alive": True}, {"kind": "warm", "now": 2000, "alive": False},
        {"kind": "warm", "now": 2500, "alive": True}, {"kind": "warm", "now": 2000 + si.WARMUP_STALE_MS + 1, "alive": True}, {"kind": "registry", "now": 5000, "alive": True},
        {"kind": "registry", "now": 5000 + si.REGISTRY_STALE_MS, "alive": True}, {"kind": "registry", "now": 5000 + si.REGISTRY_STALE_MS + 1, "alive": True},
        {"kind": "warm", "now": 9, "alive": True, "spawn": "throw"}, {"kind": "registry", "now": 9, "alive": True, "spawn": "nopid", "cwd": str(tmp_path / "other")},
        {"kind": "warm", "now": 9, "alive": True, "noData": True}, {"kind": "registry", "now": 9, "alive": True, "env": {"ODD_CLAUDE_DATA": "/x", "CLAUDE_PLUGIN_DATA": "/y", "K": "v"}, "cwd": str(tmp_path / "third")},
    ]
    dv, dp = str(tmp_path / "dv"), str(tmp_path / "dp")
    body = """
      const spawned = []; const results = [];
      for (const s of c.steps) {
        const ctx = {dataDir: s.noData ? undefined : c.dir, env: s.env ?? {}, now: () => s.now, isAlive: () => s.alive,
          spawnChild: (args, env) => { spawned.push([args, env]); if (s.spawn === 'throw') throw new Error('nope'); return s.spawn === 'nopid' ? undefined : 4242; }};
        try { results.push(m.launchLocked(s.kind, s.cwd ?? c.cwd, ctx)); } catch (e) { results.push('ERR ' + e.message); }
      }
      return {results, spawned};"""
    want = node(body, [{"steps": steps, "dir": dv, "cwd": cwd}])[0]
    results, spawned = [], []
    for s in steps:
        def spawn(args, env, s=s):
            spawned.append([args, env])
            if s.get("spawn") == "throw":
                raise RuntimeError("nope")
            return None if s.get("spawn") == "nopid" else 4242

        ctx = si.LaunchCtx(None if s.get("noData") else dp, s.get("env", {}), spawn, now=lambda s=s: s["now"], is_alive=lambda p, s=s: s["alive"])
        try:
            results.append(si.launch_locked(s["kind"], s.get("cwd", cwd), ctx))
        except Exception as e:
            results.append("ERR " + str(e))
    norm = json.loads(json.dumps({"results": results, "spawned": spawned}).replace(dp, "<D>"))
    assert norm == json.loads(json.dumps(want).replace(dv, "<D>"))
    assert norm["results"][:6] == ["launched", "locked", "launched", "locked", "launched", "launched"]


def test_real_integration_deps_wiring(tmp_path):
    base = str(tmp_path)
    cwd = os.path.join(base, "proj")
    os.makedirs(os.path.join(cwd, ".codegraph"))
    # only unresolvable data dirs: a real one would spawn real detached children
    cases = [{"env": {"ODD_CLAUDE_DATA": "relative"}, "home": base, "cwd": cwd}, {"env": {"ODD_CLAUDE_HOME": "rel"}, "home": base, "cwd": "/"},
             {"env": {"ODD_CLAUDE_DATA": "relative"}, "home": base, "cwd": base}]
    body = """
      const logs = []; const d = m.realIntegrationDeps(c.home, c.env, (x) => logs.push(x), {});
      d.launchWarmup(c.cwd); d.launchRegistryRefresh(c.cwd);
      return {logs, broad: d.isBroadDir(c.cwd), idx: d.hasIndex(c.cwd), trusted: d.isTrusted(c.cwd), home: d.home};"""
    want = node(body, cases)
    got = []
    for c in cases:
        logs = []
        d = si.real_integration_deps(c["home"], c["env"], logs.append)
        d.launch_warmup(c["cwd"])
        d.launch_registry_refresh(c["cwd"])
        got.append({"logs": logs, "broad": d.is_broad_dir(c["cwd"]), "idx": d.has_index(c["cwd"]), "trusted": d.is_trusted(c["cwd"]), "home": d.home})
    assert got == want
