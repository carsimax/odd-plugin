from typing import Any

from .isolation import ARMS
from .stats import summarize


def _f(v: float | None, d: int = 2) -> str:
    return "n/a" if v is None else f"{v:.{d}f}"


def _cell(s: dict[str, Any], d: int = 2, scale: float = 1) -> str:
    if s["n"] == 0:
        return "n/a"
    return " / ".join(_f(None if s[k] is None else s[k] / scale, d) for k in ("mean", "median", "stdev"))


def render_report(records0: list[dict[str, Any]], outcome: dict[str, Any] | None = None) -> str:
    """report.md: per arm and per task aggregation of the run records. Metric cells read `mean / median / stdev`."""
    all_ = records0
    invalid = [r for r in all_ if r["status"] == "invalid"]
    records = [r for r in all_ if r["status"] != "invalid"]
    arms = [a for a in ARMS if any(r["arm"] == a for r in all_)]
    lines: list[str] = ["# Eval report", ""]
    planned = f" of {outcome['planned']} planned; recorded cost {outcome['spent_usd']:.2f} USD" if outcome else ""
    inv = f"; {len(invalid)} invalid (excluded from the stats)" if invalid else ""
    lines.append(f"Runs: {len(all_)}{planned}{inv}.")
    if outcome and outcome.get("stopped"):
        lines += ["", f"Stopped by the budget guard: {outcome['stopped']['reason']}; {outcome['stopped']['skipped']} runs not started."]
    lines += ["", "## Per arm", "", "Metric cells read mean / median / stdev (sample stdev; n/a when no data).", "",
              "| arm | runs | pass rate | cost USD | tokens | wall s | subagents | visible tests modified | invalid | runs with denials | mean denials |", "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for arm in arms:
        rs = [r for r in records if r["arm"] == arm]
        graded = [r for r in rs if r["passed"] is not None]
        ok = len([r for r in graded if r["passed"]])
        rate = f"{ok}/{len(graded)}" + (f" ({int(100 * ok / len(graded) + 0.5)}%)" if graded else "")
        lines.append(
            f"| {arm} | {len(rs)} | {rate} | {_cell(summarize([r['cost_usd'] for r in rs]), 3)} | {_cell(summarize([(r['tokens'] or {}).get('total') for r in rs]), 0)} | {_cell(summarize([r['wall_ms'] for r in rs]), 1, 1000)} | "
            f"{_cell(summarize([r['subagents'] for r in rs]), 2)} | {len([r for r in rs if r['visible_tests_modified']])} | {len([r for r in invalid if r['arm'] == arm])} | "
            f"{len([r for r in rs if (r['permission_denials'] or 0) > 0])} | {_f(summarize([r['permission_denials'] for r in rs])['mean'])} |"
        )
    names = sorted({n for r in records for n in (r.get("checks") or {})})

    def rate_of(rs: list[dict[str, Any]], n: str) -> str:
        g = [r for r in rs if r.get("checks") and n in r["checks"]]
        ok = len([r for r in g if r["checks"].get(n)])
        return f"{ok}/{len(g)}" + (f" ({int(100 * ok / len(g) + 0.5)}%)" if g else "")

    if names:
        lines += ["", "Check pass rates per arm:", "", f"| arm | {' | '.join(f'check {n}' for n in names)} |", f"| --- | {' | '.join('---' for _ in names)} |"]
        for arm in arms:
            lines.append(f"| {arm} | {' | '.join(rate_of([r for r in records if r['arm'] == arm], n) for n in names)} |")
    tasks = sorted({r["task"] for r in records})
    lines += ["", "## Per task", "", f"| task | {' | '.join(f'{a} pass | {a} cost USD (mean)' for a in arms)} |", f"| --- | {' | '.join('--- | ---' for _ in arms)} |"]
    for t in tasks:
        cols = []
        for a in arms:
            rs = [r for r in records if r["task"] == t and r["arm"] == a]
            graded = [r for r in rs if r["passed"] is not None]
            cols.append(f"{len([r for r in graded if r['passed']])}/{len(graded)} | {_f(summarize([r['cost_usd'] for r in rs])['mean'], 3)}")
        lines.append(f"| {t} | {' | '.join(cols)} |")
    if names:
        lines += ["", "Check pass rates per task:", "", f"| task | {' | '.join(f'{a} {n}' for a in arms for n in names)} |", f"| --- | {' | '.join('---' for _ in arms for _ in names)} |"]
        for t in tasks:
            cells = [rate_of([r for r in records if r["task"] == t and r["arm"] == a], n).split(" (")[0] for a in arms for n in names]
            lines.append(f"| {t} | {' | '.join(cells)} |")
    if invalid:
        lines += ["", "## Invalid runs (excluded from the stats above)", "", *(f"- {a}: {len([r for r in invalid if r['arm'] == a])}" for a in arms), "", *(f"- {r['run_id']}: invalid{' (' + r['error'] + ')' if r.get('error') else ''}" for r in invalid)]
    bad = [r for r in records if r["status"] != "ok"]
    if bad:
        lines += ["", "## Runs with problems", "", *(f"- {r['run_id']}: {r['status']}{' (' + r['error'] + ')' if r.get('error') else ''}" for r in bad)]
    return "\n".join(lines) + "\n"
