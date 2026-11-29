"""`uv run python -m bench <command>`:

  run      --out <results.json|dir> [--subject odd|oracle|both] [--journey <id>]... [--repeat K]
  compare  <odd.json> <oracle.json> [--out <dir|name.json>]
  hooks    [--runs N] [--out file.json]
  eval     [--tasks a,b] [--arms ...] [--model opus] [--trials 3] ... (see docs/eval/README.md)

`run` drives the journeys against odd (real MCP server, hooks and CLI as processes of this Python) and/or the upstream oracle binary and writes the
result JSON. With `both` the two results are written side by side: `--out <dir>` gets `odd.json`, `oracle.json`, `comparison.json` and `report.md`;
`--out <name>.json` gets `<name>.odd.json`, `<name>.oracle.json`, `<name>.comparison.json` and `<name>.report.md`. `--repeat K` (default 3) runs each
journey K times. `compare` rebuilds the comparison and report from saved results (exit 2 on unreadable, invalid or swapped input)."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from .compare import compare_results, same_json
from .journey import expected_projection, run_journey
from .journeys import JOURNEY_DEFS, journeys_for
from .report import aggregate_repeats, build_result, render_report
from .schema import validate_result
from .subjects.odd import odd_subject
from .subjects.oracle import DIVERGENCES, capture_oracle_version, oracle_available, oracle_binary_path, oracle_expected, oracle_subject

DEFAULT_REPEATS = 3
USAGE = "usage: python -m bench run --out <results.json|dir> [--subject odd|oracle|both] [--journey <id>]... [--repeat K]\n       python -m bench compare <odd.json> <oracle.json> [--out <dir|name.json>]\n       python -m bench hooks [--runs N] [--out file.json]\n       python -m bench eval [options] (see docs/eval/README.md)"
RUN_USAGE = "usage: python -m bench run --out <results.json|dir> [--subject odd|oracle|both] [--journey <id>]... [--repeat K]"
COMPARE_USAGE = "usage: python -m bench compare <odd.json> <oracle.json> [--out <dir|name.json>]"


def repo_root() -> Path:
    """The repository checkout this bench runs from (`src/odd_claude` sits two levels below it); the installer is pointed at it with `--source`."""
    import odd_claude

    return Path(odd_claude.__file__).resolve().parents[2]


def parse_run(argv: list[str]) -> dict[str, Any]:
    only: list[str] = []
    out: str | None = None
    subject = "odd"
    repeat: int | None = None
    i = 0

    def nxt() -> str | None:
        nonlocal i
        i += 1
        return argv[i] if i < len(argv) else None

    while i < len(argv):
        a = argv[i]
        if a == "--out":
            out = nxt()
        elif a == "--journey":
            only.append(nxt() or "")
        elif a == "--subject":
            v = nxt()
            if v not in ("odd", "oracle", "both"):
                return {"only": only, "subject": subject, "error": f"--subject must be odd, oracle or both (got {v})"}
            subject = v
        elif a == "--repeat":
            raw = nxt() or ""
            if not re.fullmatch(r"\d+", raw) or not 1 <= int(raw) <= 20:
                return {"only": only, "subject": subject, "error": f"--repeat must be an integer from 1 to 20 (got {raw})"}
            repeat = int(raw)
        else:
            return {"only": only, "subject": subject, "error": f"unknown argument: {a}"}
        i += 1
    if not out:
        return {"only": only, "subject": subject, "error": RUN_USAGE}
    return {"out": out, "only": only, "subject": subject, **({"repeat": repeat} if repeat is not None else {})}


def tilde_path(p: str) -> str:
    """A path under the home directory as `~/...`: recorded metadata names no user."""
    home = str(Path.home())
    return "~" if p == home else f"~{p[len(home):]}" if p.startswith(home + os.sep) else p


def output_paths(out: str, subject: str) -> dict[str, str]:
    """Where each subject's result goes: the one file, or (with `both`) a pair next to each other."""
    if subject != "both":
        return {subject: out}
    if out.endswith(".json"):
        return {"odd": re.sub(r"\.json$", ".odd.json", out), "oracle": re.sub(r"\.json$", ".oracle.json", out)}
    return {"odd": os.path.join(out, "odd.json"), "oracle": os.path.join(out, "oracle.json")}


def comparison_paths(out: str) -> dict[str, str]:
    """Where the comparison goes: `<dir>/comparison.json` + `<dir>/report.md`, or next to a `<name>.json` as `<name>.comparison.json` / `<name>.report.md`."""
    if out.endswith(".json"):
        return {"comparison": re.sub(r"\.json$", ".comparison.json", out), "report": re.sub(r"\.json$", ".report.md", out)}
    return {"comparison": os.path.join(out, "comparison.json"), "report": os.path.join(out, "report.md")}


def declared_divergences() -> dict[str, list[str]]:
    """Journey id to the declared reasons the oracle's expectation differs from the shared one: the divergences the oracle subject
    declares, plus the product default RDD mode (on, where odd's is off) wherever a journey inspects it. Derived from the same
    expectation functions the oracle runs with, so the list cannot drift from what the oracle row is checked against."""
    out: dict[str, list[str]] = {}
    for d in JOURNEY_DEFS:
        if same_json(oracle_expected(d), expected_projection(d)):
            continue
        reasons = [f"step {x['step'] + 1}: {x['comment']}" for x in DIVERGENCES if x["journey"] == d.id]
        own = {x["step"] for x in DIVERGENCES if x["journey"] == d.id}
        steps = oracle_expected(d)["steps"]
        if any(i not in own and not same_json(steps[i], {"step": s["do"]["kind"], **s["expect"]}) for i, s in enumerate(d.steps)):
            reasons.append("product default RDD mode is on (odd: off)")
        out[d.id] = reasons
    return out


def _read_result(path: str) -> tuple[dict[str, Any] | None, str | None]:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return None, f"cannot read {path}: {e}"
    errs = validate_result(raw)
    if errs:
        return None, f"invalid result {path}: {'; '.join(errs[:5])}"
    return raw, None


def run_compare(odd_file: str, oracle_file: str, out: str | None = None) -> dict[str, Any]:
    """Rebuilds the comparison from two saved results (no journey runs). Writes comparison.json and report.md only when `out` is given and the inputs are valid."""
    o, o_err = _read_result(odd_file)
    r, r_err = _read_result(oracle_file)
    error = o_err or r_err
    if error is None:
        if o["meta"]["subject"] != "odd":  # type: ignore[index]
            error = f"expected the odd result first, but {odd_file} is the {o['meta']['subject']} result"  # type: ignore[index]
        elif r["meta"]["subject"] != "oracle":  # type: ignore[index]
            error = f"expected the oracle result second, but {oracle_file} is the {r['meta']['subject']} result"  # type: ignore[index]
    if error is not None:
        return {"code": 2, "report": "", "error": error}
    comparison = compare_results(o, r)  # type: ignore[arg-type]
    report = render_report(comparison)
    if out is not None:
        p = comparison_paths(out)
        os.makedirs(os.path.dirname(p["comparison"]) or ".", exist_ok=True)
        Path(p["comparison"]).write_text(json.dumps(comparison, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        Path(p["report"]).write_text(report, encoding="utf-8")
    return {"code": 0, "report": report}


def _git_head(cwd: Path) -> str:
    r = subprocess.run(["git", "rev-parse", "HEAD"], cwd=cwd, capture_output=True, text=True, check=False)
    return r.stdout.strip() or "unknown"


def _run_subject(subject: Any, only: list[str], repeat: int) -> dict[str, Any]:
    all_ = journeys_for(subject)
    selected = [j for j in all_ if j.id in only] if only else all_
    missing = [i for i in only if not any(j.id == i for j in all_)]
    if missing:
        return {"error": f"unknown journey: {', '.join(missing)}", "failed": 0}
    rows = []
    divergences = declared_divergences() if subject.name == "oracle" else {}
    for j in selected:
        # Fresh sandbox and fresh processes for every repeat; unsupported journeys do not run, so once is enough.
        runs = [run_journey(j) for _ in range(1 if j.unsupported is not None else repeat)]
        row = aggregate_repeats(runs)
        rows.append({**row, "divergence": divergences[j.id]} if divergences.get(j.id) else row)
    if subject.name == "oracle":
        binary = (tilde_path(oracle_binary_path()), capture_oracle_version(), "binary-only")
    else:
        from odd_claude.lib.version import plugin_version

        root = repo_root()
        binary = ("odd-claude mcp review", plugin_version(str(root)), _git_head(root))
    result = build_result(subject.name, rows, *binary, repeats=repeat)
    errs = validate_result(result)
    if errs:
        return {"error": f"invalid {subject.name} result: {'; '.join(errs)}", "failed": 0}
    for r in rows:
        print(f"{subject.name:<6} {r['status']:<11} {r['id']}{'  (' + r['reason'] + ')' if r.get('reason') else ''}")
    return {"result": result, "failed": result["aggregate"]["counts"]["failed"]}


def _main_run(argv: list[str]) -> int:
    args = parse_run(argv)
    if args.get("error"):
        print(args["error"], file=sys.stderr)
        return 2
    wanted = [odd_subject] if args["subject"] == "odd" else [oracle_subject] if args["subject"] == "oracle" else [odd_subject, oracle_subject]
    if oracle_subject in wanted and not oracle_available():
        print(f"oracle binary not found: {oracle_binary_path()} (set ODD_BENCH_ORACLE_BIN, or use --subject odd)", file=sys.stderr)
        return 2
    paths = output_paths(args["out"], args["subject"])
    failed = 0
    results: dict[str, Any] = {}
    for subject in wanted:
        r = _run_subject(subject, args["only"], args.get("repeat", DEFAULT_REPEATS))
        if r.get("error") or "result" not in r:
            print(r.get("error"), file=sys.stderr)
            return 2 if str(r.get("error")).startswith("unknown journey") else 3
        file = paths[subject.name]
        os.makedirs(os.path.dirname(file) or ".", exist_ok=True)
        Path(file).write_text(json.dumps(r["result"], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        failed += r["failed"]
        results[subject.name] = r["result"]
    if "odd" in results and "oracle" in results and args["subject"] == "both":
        p = comparison_paths(args["out"])
        comparison = compare_results(results["odd"], results["oracle"])
        os.makedirs(os.path.dirname(p["comparison"]) or ".", exist_ok=True)
        Path(p["comparison"]).write_text(json.dumps(comparison, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        Path(p["report"]).write_text(render_report(comparison), encoding="utf-8")
        print(f"wrote {p['comparison']} and {p['report']}")
    return 1 if failed > 0 else 0


def _main_compare(argv: list[str]) -> int:
    files: list[str] = []
    out: str | None = None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--out":
            i += 1
            out = argv[i] if i < len(argv) else None
            if not out:
                print("--out needs a value", file=sys.stderr)
                return 2
        elif a.startswith("--"):
            print(f"unknown argument: {a}\n{COMPARE_USAGE}", file=sys.stderr)
            return 2
        else:
            files.append(a)
        i += 1
    if len(files) != 2:
        print(f"compare needs two files: <odd.json> <oracle.json>\n{COMPARE_USAGE}", file=sys.stderr)
        return 2
    res = run_compare(files[0], files[1], out)
    if res.get("error"):
        print(res["error"], file=sys.stderr)
        return res["code"]
    if out is None:
        print(res["report"])
    else:
        p = comparison_paths(out)
        print(f"wrote {p['comparison']} and {p['report']}")
    return 0


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(USAGE)
        return 0 if argv else 2
    cmd, rest = argv[0], argv[1:]
    if cmd == "run":
        if "--help" in rest or "-h" in rest:
            print(RUN_USAGE)
            return 0
        return _main_run(rest)
    if cmd == "compare":
        if "--help" in rest or "-h" in rest:
            print(COMPARE_USAGE)
            return 0
        return _main_compare(rest)
    if cmd == "hooks":
        from . import hookstart

        if "--help" in rest or "-h" in rest:
            print(hookstart.USAGE)
            return 0
        return hookstart.main(rest)
    if cmd == "eval":
        from .eval import cli as eval_cli

        return eval_cli.main_argv(rest)
    print(f"unknown command: {cmd}\n{USAGE}", file=sys.stderr)
    return 2
