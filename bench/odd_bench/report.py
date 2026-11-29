"""Result building, K-repeat aggregation and the human-readable comparison report (`report.md`)."""
import math
import platform
import sys
from datetime import UTC, datetime
from typing import Any

from .compare import JOURNEY_TOTAL_OP, efficiency_verdict, same_json
from .metrics import DIMENSION_NAMES, aggregate_metrics, jnum, summarize_latency
from .schema import RESULT_SCHEMA_ID

# The hook startup metric (L8): black-box startup of `odd-claude hook <Event>` (see hookstart.py and docs/bench.md). It replaces the Node-era
# import-phase figures of the TS bench, which are not comparable.
HOOK_STARTUP_METRIC = "hook_startup_ms"
HOOK_IMPORT_METRIC = "hook_import_ms"


def runtime_version() -> str:
    """The runtime that ran the bench, stored under `meta.node` (the v1 schema key, kept so old and new results validate alike)."""
    return f"python {platform.python_version()}"


def build_result(subject: str, rows: list[dict[str, Any]], binary_path: str, binary_version: str, commit: str, repeats: int | None = None) -> dict[str, Any]:
    counts = {"passed": 0, "failed": 0, "unsupported": 0}
    for r in rows:
        counts[r["status"]] += 1
    with_metrics = [r["metrics"] for r in rows if r.get("metrics")]
    now = datetime.now(UTC)
    meta: dict[str, Any] = {
        "subject": subject, "binary": {"path": binary_path, "version": binary_version}, "node": runtime_version(),
        "os": {"platform": sys.platform, "arch": platform.machine(), "release": platform.release()}, "commit": commit,
        "started_at": now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z",
    }
    if repeats is not None:
        meta["repeats"] = repeats
    return {"schema": RESULT_SCHEMA_ID, "meta": meta, "journeys": rows, "aggregate": {"counts": counts, "metrics": aggregate_metrics(with_metrics) if with_metrics else None}}


# ---------------------------------------------------------------------------------------------------------------------------
# K repeats
# ---------------------------------------------------------------------------------------------------------------------------


def _run_total(m: dict[str, Any]) -> float:
    total = 0.0
    for op, s in m["latency"].items():
        if op != JOURNEY_TOTAL_OP:
            total += sum(s["samples_ms"]) if s.get("samples_ms") else s["median_ms"] * s["samples"]
    return total


def aggregate_repeats(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Folds the K runs of one journey into one row. Friction is deterministic, so every passed run must agree on it (otherwise the journey
    is `failed` as unstable, never averaged); latency samples are pooled per operation and `journey.total` holds one sample per run (the
    sum of that run's process times), so its median is the median of K whole-journey times."""
    if not runs:
        raise ValueError("aggregate_repeats needs at least one run")
    first = runs[0]
    if first["status"] == "unsupported":
        return first
    failed = next((r for r in runs if r["status"] == "failed"), None)
    with_metrics = [r for r in runs if r.get("metrics") is not None]
    base = failed or first
    pooled: dict[str, list[float]] = {}
    for r in with_metrics:
        for op, s in r["metrics"]["latency"].items():
            if op != JOURNEY_TOTAL_OP:
                pooled[op] = [*pooled.get(op, []), *(s["samples_ms"] if s.get("samples_ms") else [s["median_ms"]] * s["samples"])]
    metrics = {**first["metrics"], "latency": {}}
    for op, xs in pooled.items():
        metrics["latency"][op] = summarize_latency(xs)
    if with_metrics:
        metrics["latency"][JOURNEY_TOTAL_OP] = summarize_latency([_run_total(r["metrics"]) for r in with_metrics])
    status, reason = base["status"], base.get("reason")
    if failed:
        reason = f"repeat failed: {failed.get('reason') or 'unknown'}"
    else:
        unstable = [n for n in DIMENSION_NAMES if any(not same_json(r["metrics"][n], first["metrics"][n]) for r in with_metrics)]
        if any(not same_json(r["metrics"]["blocks"], first["metrics"]["blocks"]) for r in with_metrics):
            unstable.append("blocks")
        if unstable:
            status, reason = "failed", f"unstable across repeats: {', '.join(unstable)}"
    row = {**base, "status": status}
    if reason is not None:
        row["reason"] = reason
    row["metrics"] = metrics
    return row


# ---------------------------------------------------------------------------------------------------------------------------
# report.md
# ---------------------------------------------------------------------------------------------------------------------------


def _esc(s: str) -> str:
    return s.replace("|", "\\|").replace("\n", " ")


def _js_round(x: float) -> float:
    return math.floor(x + 0.5)


def _num(n: Any) -> str:
    if n is None:
        return "n/a"
    if isinstance(n, int) or (isinstance(n, float) and n.is_integer()):
        return str(int(n))
    return str(jnum(_js_round(n * 100) / 100))


def _ms(n: float) -> str:
    return f"{jnum(_js_round(n * 10) / 10)} ms"


def _meta_line(label: str, m: dict[str, Any]) -> str:
    return f"- {label}: {m['binary']['version']} ({_esc(m['binary']['path'])}), commit {m['commit'][:12]}, runtime {m['node']}, {m['os']['platform']} {m['os']['arch']} {m['os']['release']}, repeats: {m.get('repeats', 1)}, started {m['started_at']}"


def _journey_section(j: dict[str, Any]) -> list[str]:
    out = [f"### {j['id']}", "", f"Outcome projection: **{j['outcome']}**", "", "| metric | odd | oracle | verdict |", "| --- | --- | --- | --- |"]
    for name, m in j["metrics"].items():
        out.append(f"| {name} | {_num(m['odd'])} | {_num(m['oracle'])} | {m['verdict']} |")
    t = j["latency"].get(JOURNEY_TOTAL_OP)
    if t and t.get("oracle"):
        ratio = "n/a" if t["ratio"] is None else f"{t['ratio']:.2f}"
        out.append(f"| latency (median of whole-journey time) | {_ms(t['odd']['median_ms'])} | {_ms(t['oracle']['median_ms'])} | {t['verdict']} (ratio {ratio}; p95 {_ms(t['odd']['p95_ms'])} vs {_ms(t['oracle']['p95_ms'])}) |")
    return [*out, ""]


def render_report(c: dict[str, Any]) -> str:
    """Renders the comparison as Markdown. Pure: no clock, no I/O."""
    ev = efficiency_verdict(c)
    s, th = c["summary"], c["thresholds"]
    L: list[str] = ["# Efficiency report: odd-claude vs upstream oracle", ""]
    skew = c["odd"]["binary"]["version"] != c["oracle"]["binary"]["version"]
    L += ["## Run", "", _meta_line("odd", c["odd"]), _meta_line("oracle", c["oracle"]), "",
          "Both subjects ran in the same bench invocation on this machine, each journey in fresh processes inside its own sandbox, repeated `repeats` times; latency uses the median of the repeats.",
          f"The oracle is {c['oracle']['binary']['version']}; the journeys were ported from sources pinned at 08317b9 (version skew, see docs/bench.md)." if skew else "", ""]
    per = "; ".join(f"{k} ±{t['absolute']} or {t['relative'] * 100:g}%" for k, t in th["per_metric"].items()) or "no per-metric overrides"
    L += ["## Summary", "",
          f"- journeys: {s['journeys']['total']}; comparable: {s['journeys']['comparable']} of {s['journeys']['total']}; divergent: {s['journeys']['divergent']}; unsupported: {s['journeys']['unsupported']}; not comparable: {s['journeys']['not_comparable']}; missing: {s['journeys']['missing']}",
          f"- outcome projections on comparable journeys: equal {s['outcome']['equal']}, different {s['outcome']['different']}",
          f"- thresholds: counts exact (±{th['default']['absolute']}, {th['default']['relative'] * 100:g}%); {per}; latency: ratio of medians within ×{1 + th['latency']['tolerance']:.2f} (or {th['latency']['floor_ms']} ms apart) is equal",
          "", "Per metric over the comparable journeys (lower is better; totals sum journeys where both sides are observable):", "",
          "| metric | equal | better | worse | not_comparable | odd total | oracle total |", "| --- | --- | --- | --- | --- | --- | --- |"]
    for name in (*DIMENSION_NAMES, "blocks"):
        p = s["per_metric"].get(name)
        if p:
            L.append(f"| {name} | {' | '.join(str(p['verdicts'][v]) for v in ('equal', 'better', 'worse', 'not_comparable'))} | {_num(p['odd_total'])} | {_num(p['oracle_total'])} |")
    lat = s["latency"]
    mr = "n/a" if lat["median_ratio"] is None else f"{lat['median_ratio']:.2f}"
    L += ["", f"Latency (whole-journey time, median of repeats): {lat['compared']} journeys compared; equal {lat['verdicts']['equal']}, better {lat['verdicts']['better']}, worse {lat['verdicts']['worse']}; median ratio {mr} (odd / oracle, below 1 is faster); p95 per journey is in the tables below.", ""]

    L += ["## Efficiency verdict", "", "Is odd-claude at least as efficient as upstream on the comparable journeys, per dimension? (`less_efficient` as soon as one comparable journey is worse; latency by the overall median ratio.)", "",
          "| dimension | verdict | equal | better | worse | note |", "| --- | --- | --- | --- | --- | --- |"]
    for d in ev["dimensions"]:
        L.append(f"| {d['dimension']} | {d['verdict']} | {d['equal']} | {d['better']} | {d['worse']} | {_esc(d['note'])} |")
    bad = [d["dimension"] for d in ev["dimensions"] if d["verdict"] == "less_efficient"]
    overall = ev["overall"]
    L += ["", f"Overall: odd-claude is at least as efficient as upstream on all {s['journeys']['comparable']} comparable journeys, in every assessable dimension." if overall == "at_least_as_efficient"
          else f"Overall: odd-claude is less efficient than upstream in: {', '.join(bad)}. Read the caveats below before concluding anything." if overall == "less_efficient"
          else "Overall: nothing could be assessed (no comparable journey).",
          "", "Caveats (accounting conventions, see docs/bench.md):", "",
          "- Human prompts: odd asks the human to approve a reviewer cost forecast before running reviewers; the oracle has no cost forecast, so its only human prompt is the consent answer. Odd therefore shows more prompts by design (a safety step, not friction a user of the oracle avoids by being smarter).",
          "- Commands: every process is one command. Starting and inspecting a review cost two commands on the oracle (its status preflight, then the start); odd does it in one call.",
          "- `git_subprocesses` counts only `git` invocations that go through the sandbox `PATH` shim (what each product spawns); a git call made by an absolute path or an in-process library is invisible, and setup git calls are never counted.",
          "- `manual_tokens` is a proxy (bytes / 4 of declared human text); `human_surface_bytes` counts stdout and stderr, so it compares how verbose each product is, not how useful.",
          f"- Latency compares different surfaces (odd: MCP server, hooks and CLI processes; oracle: one native binary per command), so it is a same-machine cost comparison, not a quality one.{f' The oracle is {c['oracle']['binary']['version']}, not the pinned reference.' if skew else ''}",
          f"- Hook startup: the black-box startup of `odd-claude hook <Event>` is its own metric, `{HOOK_STARTUP_METRIC}` (with `{HOOK_IMPORT_METRIC}` from `python -X importtime`), measured by `python -m bench hooks` and not part of the journeys; the Node-era import-phase figures are not comparable (docs/bench.md).",
          f"- Unsupported ({s['journeys']['unsupported']}), divergent ({s['journeys']['divergent']}) and not comparable ({s['journeys']['not_comparable']}) journeys are excluded from every verdict above.", ""]

    cmp_ = [j for j in c["journeys"] if j["kind"] == "comparable"]
    L += ["## Journeys", "", "Comparable journeys: odd vs oracle per metric." if cmp_ else "No comparable journey.", ""]
    for j in cmp_:
        L += _journey_section(j)

    nc = [j for j in c["journeys"] if j["kind"] == "not_comparable"]
    L += ["## Not comparable journeys", "", "Both products ran these, but a measurement says the numbers cannot be read as efficiency (for example the oracle's gate never decides, so its near-zero cost is no win for it). Never counted as wins or losses; the raw numbers are shown for information.", ""]
    if nc:
        L += ["| journey | why | commands odd/oracle | git_subprocesses odd/oracle | latency odd/oracle |", "| --- | --- | --- | --- | --- |"]
        for j in nc:
            t = j["latency"].get(JOURNEY_TOTAL_OP)
            cm, gm = j["metrics"].get("commands_to_completion") or {}, j["metrics"].get("git_subprocesses") or {}
            lat_cell = f"{_ms(t['odd']['median_ms'])} / {_ms(t['oracle']['median_ms'])}" if t and t.get("oracle") else "n/a"
            L.append(f"| {j['id']} | {_esc('; '.join(j.get('not_comparable') or []))} | {_num(cm.get('odd'))} / {_num(cm.get('oracle'))} | {_num(gm.get('odd'))} / {_num(gm.get('oracle'))} | {lat_cell} |")
        L.append("")
    else:
        L += ["None.", ""]

    unsup = [j for j in c["journeys"] if j["kind"] in ("unsupported", "missing")]
    L += ["## Unsupported journeys", "", "The oracle cannot express these (marked, never faked); they are not wins or losses.", ""]
    if unsup:
        L += ["| journey | reason |", "| --- | --- |", *(f"| {j['id']} | {_esc(j.get('reason') or ('not present in the oracle result' if j['kind'] == 'missing' else 'unsupported'))} |" for j in unsup), ""]
    else:
        L += ["None.", ""]

    div = [j for j in c["journeys"] if j["kind"] == "divergent"]
    L += ["## Declared divergences", "", "Where the oracle legitimately behaves differently from the shared expectation. Declared findings, never counted as wins or losses; the raw numbers are shown for information.", ""]
    if div:
        L += ["| journey | divergence | human_prompts odd/oracle | commands odd/oracle |", "| --- | --- | --- | --- |"]
        for j in div:
            hp, cm = j["metrics"].get("human_prompts") or {}, j["metrics"].get("commands_to_completion") or {}
            L.append(f"| {j['id']} | {_esc('; '.join(j.get('divergence') or []))} | {_num(hp.get('odd'))} / {_num(hp.get('oracle'))} | {_num(cm.get('odd'))} / {_num(cm.get('oracle'))} |")
        L.append("")
    else:
        L += ["None.", ""]

    L += ["## How to read", "", "- `equal | better | worse | not_comparable` are from odd's point of view; lower is better for every metric. `not_comparable` means a side is unobservable, unsupported, divergent or marked as not comparable.",
          "- Counts are exact by default; bytes and tokens tolerate 10%; latency uses the ratio of medians with the tolerance above. Details, derivations and limits: docs/bench.md.", ""]
    return "\n".join(L)

