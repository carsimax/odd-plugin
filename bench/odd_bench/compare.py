"""Comparison format (`odd-claude.bench-comparison/v1`): odd vs oracle per journey per metric. Lower is better for every dimension."""
import json
from typing import Any

from .metrics import DIMENSION_NAMES, blocks_total, round3

COMPARISON_SCHEMA_ID = "odd-claude.bench-comparison/v1"
# Counts (prompts, commands, blocks, model runs, git, recovery) are exact; bytes and the token proxy tolerate 10% (the two products word their output differently).
# Two values are `equal` when |odd - oracle| <= max(absolute, relative * max(odd, oracle)). Latency compares the ratio of medians: equal when
# 1/(1+tolerance) <= odd/oracle <= 1+tolerance, or when the medians differ by at most `floor_ms`.
DEFAULT_THRESHOLDS: dict[str, Any] = {
    "default": {"relative": 0, "absolute": 0},
    "per_metric": {"human_surface_bytes": {"relative": 0.1, "absolute": 0}, "manual_tokens": {"relative": 0.1, "absolute": 0}},
    "latency": {"tolerance": 0.25, "floor_ms": 5},
}
# The per-operation sample the runner adds to every journey: the sum of every process time of one run, one sample per repeat.
JOURNEY_TOTAL_OP = "journey.total"
VERDICTS = ("equal", "better", "worse", "not_comparable")


def _verdict(odd: float | None, oracle: float | None, t: dict[str, Any]) -> str:
    if odd is None or oracle is None:
        return "not_comparable"
    if abs(odd - oracle) <= max(t["absolute"], t["relative"] * max(odd, oracle)):
        return "equal"
    return "better" if odd < oracle else "worse"


def _canon(v: Any) -> Any:
    if isinstance(v, list):
        return [_canon(x) for x in v]
    if isinstance(v, dict):
        return {k: _canon(v[k]) for k in sorted(v)}
    return v


def same_json(a: Any, b: Any) -> bool:
    return json.dumps(_canon(a), sort_keys=True) == json.dumps(_canon(b), sort_keys=True)


def _comparable(r: dict[str, Any] | None) -> bool:
    return r is not None and r["status"] != "unsupported" and r.get("metrics") is not None


def _zero_verdicts() -> dict[str, int]:
    return {v: 0 for v in VERDICTS}


def _latency_verdict(odd: dict[str, Any], oracle: dict[str, Any], t: dict[str, Any]) -> tuple[Any, str]:
    if not oracle["median_ms"] > 0:
        return None, "not_comparable"
    ratio = odd["median_ms"] / oracle["median_ms"]
    out = round3(ratio)
    if abs(odd["median_ms"] - oracle["median_ms"]) <= t["floor_ms"]:
        return out, "equal"
    if ratio > 1 + t["tolerance"]:
        return out, "worse"
    if ratio < 1 / (1 + t["tolerance"]):
        return out, "better"
    return out, "equal"


def _median_of(xs: list[float]) -> float:
    s = sorted(xs)
    m = len(s) >> 1
    return s[m] if len(s) % 2 else (s[m - 1] + s[m]) / 2


def _stat(s: dict[str, Any]) -> dict[str, Any]:
    return {"samples": s["samples"], "median_ms": s["median_ms"], "p95_ms": s["p95_ms"]}


def compare_results(odd: dict[str, Any], oracle: dict[str, Any], thresholds: dict[str, Any] | None = None) -> dict[str, Any]:
    t = DEFAULT_THRESHOLDS if thresholds is None else thresholds
    th = {
        "default": t["default"],
        "per_metric": DEFAULT_THRESHOLDS["per_metric"] if t is DEFAULT_THRESHOLDS else t["per_metric"],
        "latency": t.get("latency") or DEFAULT_THRESHOLDS["latency"],
    }
    by_id = {j["id"]: j for j in oracle["journeys"]}
    summary: dict[str, Any] = {
        "outcome": {"equal": 0, "different": 0, "not_comparable": 0},
        "metrics": _zero_verdicts(),
        "journeys": {"total": 0, "comparable": 0, "divergent": 0, "unsupported": 0, "missing": 0, "not_comparable": 0},
        "per_metric": {},
        "latency": {"compared": 0, "verdicts": _zero_verdicts(), "median_ratio": None},
    }
    ratios: list[float] = []
    journeys: list[dict[str, Any]] = []
    for o in odd["journeys"]:
        r = by_id.get(o["id"])
        divergence = [*o.get("divergence", []), *((r or {}).get("divergence", []))]
        marks = list(dict.fromkeys([*o.get("not_comparable", []), *((r or {}).get("not_comparable", []))]))
        out: dict[str, Any] = {"id": o["id"], "kind": "comparable", "outcome": "not_comparable", "metrics": {}, "latency": {}}
        if r is None:
            out["kind"] = "missing"
        elif o["status"] == "unsupported" or r["status"] == "unsupported":
            out["kind"] = "unsupported"
            out["reason"] = r.get("reason") if r["status"] == "unsupported" else o.get("reason")
        elif divergence:
            out["kind"] = "divergent"
            out["divergence"] = divergence
        elif marks:
            out["kind"] = "not_comparable"
            out["not_comparable"] = marks
        summary["journeys"]["total"] += 1
        summary["journeys"][out["kind"]] += 1
        if _comparable(o) and _comparable(r):
            counted = out["kind"] == "comparable"
            if counted:
                out["outcome"] = "equal" if o.get("outcome") is not None and r.get("outcome") is not None and same_json(o["outcome"], r["outcome"]) else "different"

            def put(name: str, ov: Any, rv: Any) -> None:
                v = _verdict(ov, rv, th["per_metric"].get(name) or th["default"]) if counted else "not_comparable"
                out["metrics"][name] = {"odd": ov, "oracle": rv, "verdict": v}
                if not counted:
                    return
                p = summary["per_metric"].setdefault(name, {"verdicts": _zero_verdicts(), "odd_total": 0, "oracle_total": 0})
                p["verdicts"][v] += 1
                if ov is not None and rv is not None:
                    p["odd_total"] += ov
                    p["oracle_total"] += rv

            for name in DIMENSION_NAMES:
                put(name, o["metrics"][name]["value"], r["metrics"][name]["value"])
            ob, rb = o["metrics"]["blocks"]["value"], r["metrics"]["blocks"]["value"]
            put("blocks", None if ob is None else blocks_total(ob), None if rb is None else blocks_total(rb))
            for op, s in o["metrics"]["latency"].items():
                odds = _stat(s)
                rs = r["metrics"]["latency"].get(op)
                if rs is None:
                    out["latency"][op] = {"odd": odds, "ratio": None, "verdict": "not_comparable"}
                    continue
                rstat = _stat(rs)
                if counted:
                    ratio, verdict = _latency_verdict(odds, rstat, th["latency"])
                else:
                    ratio, verdict = (round3(odds["median_ms"] / rstat["median_ms"]) if rstat["median_ms"] > 0 else None), "not_comparable"
                out["latency"][op] = {"odd": odds, "oracle": rstat, "ratio": ratio, "verdict": verdict}
                if counted and op == JOURNEY_TOTAL_OP:
                    summary["latency"]["verdicts"][verdict] += 1
                    if ratio is not None:
                        summary["latency"]["compared"] += 1
                        ratios.append(ratio)
        summary["outcome"][out["outcome"]] += 1
        for m in out["metrics"].values():
            summary["metrics"][m["verdict"]] += 1
        journeys.append(out)
    if ratios:
        summary["latency"]["median_ratio"] = round3(_median_of(ratios))
    return {"schema": COMPARISON_SCHEMA_ID, "odd": odd["meta"], "oracle": oracle["meta"], "thresholds": th, "journeys": journeys, "summary": summary}


def efficiency_verdict(report: dict[str, Any]) -> dict[str, Any]:
    """Is odd at least as efficient as the oracle on the comparable journeys, per dimension? A friction dimension is `less_efficient` as soon as
    one comparable journey is `worse` (lower is better everywhere); latency follows the overall median ratio of per-journey totals against
    `1 + tolerance`. A dimension with nothing compared is `not_assessable`, never a pass."""
    dimensions: list[dict[str, Any]] = []
    for name in (*DIMENSION_NAMES, "blocks"):
        v = (report["summary"]["per_metric"].get(name) or {}).get("verdicts") or _zero_verdicts()
        compared = v["equal"] + v["better"] + v["worse"]
        verdict = "not_assessable" if compared == 0 else "less_efficient" if v["worse"] > 0 else "at_least_as_efficient"
        dimensions.append({"dimension": name, "verdict": verdict, "equal": v["equal"], "better": v["better"], "worse": v["worse"], "compared": compared, "note": f"{v['worse']} worse of {compared} compared"})
    lat = report["summary"]["latency"]
    tol = report["thresholds"]["latency"]["tolerance"]
    ratio = lat["median_ratio"]
    lv = "not_assessable" if ratio is None else "at_least_as_efficient" if ratio <= 1 + tol else "less_efficient"
    note = "no latency to compare" if ratio is None else f"median ratio {ratio:.2f} against a limit of {1 + tol:.2f}"
    dimensions.append({"dimension": "latency", "verdict": lv, "equal": lat["verdicts"]["equal"], "better": lat["verdicts"]["better"], "worse": lat["verdicts"]["worse"], "compared": lat["compared"], "note": note})
    assessed = [d for d in dimensions if d["verdict"] != "not_assessable"]
    overall = "not_assessable" if not assessed else "less_efficient" if any(d["verdict"] == "less_efficient" for d in assessed) else "at_least_as_efficient"
    return {"overall": overall, "dimensions": dimensions}
