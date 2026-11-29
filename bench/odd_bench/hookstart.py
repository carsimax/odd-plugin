"""Hook startup (dev-only, L8): the metric that replaces the Node-era import-phase breakdown (`hookphase`), which has no Python equivalent.

Per hook event, black-box over fresh processes (offline: no git repo, no model, own HOME and data dir):
  - `hook_startup_ms`: median wall time of `odd-claude hook <Event>` (the `odd_claude.cli.main hook` entry of this interpreter) with the event JSON on stdin;
  - `interpreter_ms`: median of a bare `python -c 0`, the floor under every sample;
  - `hook_import_ms`: median of the summed self import time that `python -X importtime` reports for the same call (null where the interpreter does not print it),
    with `modules` (count of imported modules) and `review_modules` (those under `odd_claude.review`, which a hook that does not review should not load).
The Node-era figures (`node_ms`, `boot_ms`, `import_ms`, `load_ms`, ...) measured a different runtime and are NOT comparable with these."""
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from typing import Any

HOOKS_SCHEMA = "odd-claude.bench-hooks/v2"
HOOK_ARGV = [sys.executable, "-m", "odd_claude.cli.main", "hook"]


def median(xs: list[float]) -> float:
    return float("nan") if not xs else statistics.median(xs)


def event_cases(cwd: str) -> list[dict[str, Any]]:
    """The six measured cases (RDD is off everywhere: the data dir is empty). `cwd` is a plain temp directory, never a git repo."""
    base = {"session_id": "bench-hooks", "cwd": cwd}
    return [
        {"label": "PreToolUse (Bash, not a delivery)", "event": "PreToolUse", "payload": {**base, "tool_name": "Bash", "tool_input": {"command": "ls -la"}}},
        {"label": "PreToolUse (delivery, RDD off)", "event": "PreToolUse", "payload": {**base, "tool_name": "Bash", "tool_input": {"command": "git push origin main"}}},
        {"label": "Stop (RDD off)", "event": "Stop", "payload": {**base, "stop_hook_active": False}},
        {"label": "PostToolUse", "event": "PostToolUse", "payload": {**base, "tool_name": "Read", "tool_input": {"file_path": os.path.join(cwd, "a.txt")}}},
        {"label": "SessionStart", "event": "SessionStart", "payload": {**base, "source": "startup"}},
        {"label": "UserPromptSubmit", "event": "UserPromptSubmit", "payload": {**base, "prompt": "hola"}},
    ]


_IMPORT_LINE = re.compile(r"^import time:\s+(\d+)\s+\|\s+(\d+)\s+\|\s+(.*)$")


def parse_importtime(stderr: str) -> dict[str, Any] | None:
    """Total self import time (ms) and module counts from `python -X importtime` stderr; None when there is no such line."""
    self_us, modules = 0, []
    for line in stderr.splitlines():
        m = _IMPORT_LINE.match(line)
        if m:
            self_us += int(m.group(1))
            modules.append(m.group(3).strip())
    if not modules:
        return None
    return {"import_ms": self_us / 1000, "modules": len(modules), "review_modules": len([x for x in modules if x == "odd_claude.review" or x.startswith("odd_claude.review.")])}


def _timed(argv: list[str], stdin: str, env: dict[str, str], cwd: str) -> tuple[float, str]:
    t = time.perf_counter()
    r = subprocess.run(argv, input=stdin, env=env, cwd=cwd, capture_output=True, text=True, timeout=20, check=False)
    ms = (time.perf_counter() - t) * 1000
    if r.returncode != 0:
        raise RuntimeError(f"{' '.join(argv)} exited {r.returncode}: {r.stderr}")
    return ms, r.stderr


def measure(runs: int, hook_argv: list[str] | None = None) -> list[dict[str, Any]]:
    argv_base = hook_argv or HOOK_ARGV
    root = tempfile.mkdtemp(prefix="odd-hookstart-")
    try:
        home, data, cwd = (os.path.join(root, d) for d in ("home", "data", "work"))
        for d in (home, data, cwd):
            os.makedirs(d)
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": home, "TMPDIR": root, "ODD_CLAUDE_DATA": data}
        cases = event_cases(cwd)
        interp: list[float] = []
        total: dict[str, list[float]] = {c["label"]: [] for c in cases}
        imports: dict[str, list[dict[str, Any]]] = {c["label"]: [] for c in cases}
        # Warm-up round (file cache), then `runs` samples, round-robin so machine drift hits every row alike.
        for i in range(-1, runs):
            ms, _ = _timed([sys.executable, "-c", "0"], "", env, cwd)
            if i >= 0:
                interp.append(ms)
            for c in cases:
                stdin = json.dumps(c["payload"])
                t_ms, _ = _timed([*argv_base, c["event"]], stdin, env, cwd)
                _, err = _timed([sys.executable, "-X", "importtime", *argv_base[1:], c["event"]], stdin, env, cwd)
                if i >= 0:
                    total[c["label"]].append(t_ms)
                    parsed = parse_importtime(err)
                    if parsed is not None:
                        imports[c["label"]].append(parsed)
        rows = []
        for c in cases:
            ps = imports[c["label"]]
            rows.append({
                "label": c["label"], "event": c["event"], "interpreter_ms": median(interp), "hook_startup_ms": median(total[c["label"]]),
                "hook_import_ms": median([p["import_ms"] for p in ps]) if ps else None,
                "modules": ps[0]["modules"] if ps else None, "review_modules": ps[0]["review_modules"] if ps else None, "runs": runs,
            })
        return rows
    finally:
        shutil.rmtree(root, ignore_errors=True)


def render_table(rows: list[dict[str, Any]]) -> str:
    def f(n: float | None) -> str:
        return "n/a" if n is None else f"{n:.1f}"

    head = "| case | python -c 0 | hook_startup_ms | hook_import_ms | modules | review modules |\n|---|---|---|---|---|---|"
    body = [f"| {r['label']} | {f(r['interpreter_ms'])} | {f(r['hook_startup_ms'])} | {f(r['hook_import_ms'])} | {'n/a' if r['modules'] is None else r['modules']} | {'n/a' if r['review_modules'] is None else r['review_modules']} |" for r in rows]
    return "\n".join([head, *body])


USAGE = "usage: python -m bench hooks [--runs N] [--out file.json]"


def main(argv: list[str], write: Any = sys.stdout.write) -> int:
    runs_arg = out = None
    i = 0
    # Read every flag first so a missing value fails before any measuring starts.
    while i < len(argv):
        a = argv[i]
        if a in ("--runs", "--out"):
            v = argv[i + 1] if i + 1 < len(argv) else None
            if v is None or v.startswith("--"):
                sys.stderr.write(f"{a} needs a value\n")
                return 2
            if a == "--runs":
                runs_arg = v
            else:
                out = v
            i += 2
        else:
            sys.stderr.write(f"unknown argument: {a}\n{USAGE}\n")
            return 2
    try:
        runs = int(runs_arg or "15")
    except ValueError:
        runs = 0
    if not 1 <= runs <= 200:
        sys.stderr.write("--runs must be an integer in 1..200\n")
        return 2
    rows = measure(runs)
    import platform

    runtime = f"python {platform.python_version()}, {sys.platform} {platform.machine()}"
    if out is not None:
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"schema": HOOKS_SCHEMA, "runtime": runtime, "runs": runs, "rows": rows}, indent=2) + "\n")
    write(f"median of {runs} fresh processes, ms ({runtime})\n\n{render_table(rows)}\n")
    return 0
