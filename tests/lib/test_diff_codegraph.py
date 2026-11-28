"""Differential test: Python lib/codegraph.py against the compiled v9 lib/codegraph.js on the same inputs."""
import dataclasses
import itertools
import json
import subprocess

from odd_claude.lib import codegraph as cg

from .v9_oracle import DIST, needs_v9, v9_many

pytestmark = needs_v9

_NODE = "const [url, payload] = process.argv.slice(1); const m = await import(url); const out = JSON.parse(payload).map((c) => { %s }); process.stdout.write(JSON.stringify(out));"


def node(body: str, cases: list):
    """Runs `body` (JS with `m` = the v9 module and `c` = one case) for every case; callbacks cannot cross the oracle, so they are built here."""
    r = subprocess.run(["node", "--input-type=module", "-e", _NODE % body, (DIST / "lib" / "codegraph.js").as_uri(), json.dumps(cases)],
                       capture_output=True, text=True, check=True, timeout=120)
    return json.loads(r.stdout)


def clean(o):
    return {k: v for k, v in dataclasses.asdict(o).items() if v is not None}


ENVS = [{}, {"ODD_CLAUDE_NO_CODEGRAPH_WARMUP": "1"}, {"ODD_CLAUDE_CODEGRAPH_INIT": "1"}, {"ODD_CLAUDE_CODEGRAPH_INIT": "yes", "ODD_CLAUDE_NO_CODEGRAPH_WARMUP": "on"},
        {"ODD_CLAUDE_CODEGRAPH_INIT": "TRUE"}, {"ODD_CLAUDE_CODEGRAPH_INIT": "0"}]


def test_truthy():
    vals = ["1", "true", "yes", "on", "", "0", "TRUE", " 1", "no", "false", "On"]
    assert [cg.truthy(v) for v in vals] == v9_many("codegraph", "truthy", [[v] for v in vals])


def test_plan_warmup_matrix():
    cases = [{"env": e, "i": i, "t": t, "b": b} for e, i, t, b in itertools.product(ENVS, [True, False], [True, False], [True, False])]
    expected = node("return m.planWarmup('/p', {env: c.env, hasIndex: () => c.i, isTrusted: () => c.t, isBroadDir: () => c.b});", cases)
    got = [clean(cg.plan_warmup("/p", type("D", (), {"env": c["env"], "has_index": lambda s, x, c=c: c["i"], "is_trusted": lambda s, x, c=c: c["t"],
                                                   "is_broad_dir": lambda s, x, c=c: c["b"]})())) for c in cases]
    assert got == expected and len(cases) == 48


def test_run_warmup_matrix_outcomes_args_timeouts_and_logs():
    outcomes = [{"kind": "ok"}, {"kind": "missing"}, {"kind": "timeout"}, {"kind": "failed", "detail": "exit 2"}, {"kind": "failed"}, {"kind": "failed", "detail": ""}, "throw"]
    cases = [{"env": e, "i": i, "t": t, "o": o, "init": it} for e in ENVS[:3] for i in (True, False) for t in (True, False) for o in outcomes for it in (None, 7)]
    js = """
      const calls = [], logs = [];
      const d = {env: c.env, hasIndex: () => c.i, isTrusted: () => c.t, isBroadDir: () => false, log: (x) => logs.push(x), timeoutMs: 1000,
        exec: (cmd, args, o) => { calls.push([cmd, ...args, o.cwd, o.timeoutMs]); if (c.o === 'throw') throw new Error('kaboom'); return c.o; }};
      if (c.init !== null) d.initTimeoutMs = c.init;
      return {r: m.runWarmup('/p', d), calls, logs};"""
    expected = node(js, cases)
    got = []
    for c in cases:
        calls, logs = [], []

        def ex(cmd, args, o, c=c, calls=calls):
            calls.append([cmd, *args, o["cwd"], o["timeout_ms"]])
            if c["o"] == "throw":
                raise RuntimeError("kaboom")
            return cg.ExecOutcome(c["o"]["kind"], c["o"].get("detail"))

        d = cg.WarmupDeps(env=c["env"], has_index=lambda x, c=c: c["i"], is_trusted=lambda x, c=c: c["t"], is_broad_dir=lambda x: False, exec=ex,
                          log=logs.append, timeout_ms=1000, init_timeout_ms=c["init"])
        got.append({"r": clean(cg.run_warmup("/p", d)), "calls": calls, "logs": logs})
    assert got == expected


def test_is_broad_directory_and_has_index(tmp_path):
    (tmp_path / "idx" / ".codegraph").mkdir(parents=True)
    (tmp_path / "plain").mkdir()
    h = str(tmp_path)
    args = [["/", "/h"], [h, h], [h + "/", h], [h + "/plain/..", h], [h + "/plain", h], ["/a/b/..", "/a"], ["/..", "/x"], ["/", "/"], [h, h + "//"]]
    assert [cg.is_broad_directory(*a) for a in args] == v9_many("codegraph", "isBroadDirectory", args)
    ix = [[h + "/idx"], [h + "/plain"], [h + "/missing"], [h + "/idx/.codegraph"]]
    assert [cg.real_has_index(*a) for a in ix] == v9_many("codegraph", "realHasIndex", ix)


def test_real_warmup_exec_outcomes(tmp_path):
    cwd = str(tmp_path)
    cases = [
        ["node", ["-e", "0"], {"cwd": cwd, "timeoutMs": 20000}],
        ["node", ["-e", "process.exit(3)"], {"cwd": cwd, "timeoutMs": 20000}],
        ["odd-no-such-binary-xyz", [], {"cwd": cwd, "timeoutMs": 1000}],
        ["node", ["-e", "setTimeout(()=>{},30000)"], {"cwd": cwd, "timeoutMs": 500}],
        ["node", ["-e", "process.kill(process.pid,'SIGKILL')"], {"cwd": cwd, "timeoutMs": 20000}],
        ["node", ["-e", "process.kill(process.pid,'SIGTERM')"], {"cwd": cwd, "timeoutMs": 20000}],
        ["node", ["-e", "0"], {"cwd": cwd + "/missing", "timeoutMs": 1000}],
    ]
    want = v9_many("codegraph", "realWarmupExec", cases)
    got = [clean(cg.real_warmup_exec(c, a, {"cwd": o["cwd"], "timeout_ms": o["timeoutMs"]})) for c, a, o in cases]
    assert got == want
