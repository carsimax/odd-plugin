"""Versioned result format of the bench (`odd-claude.bench-result/v1`) and its structural validator.

A result is `{schema, meta, journeys, aggregate}`. `meta.node` is the runtime version string: kept under that key so the v1 schema and the
committed baselines stay valid; in results produced by this Python bench it holds `python <version>` (see docs/bench.md)."""
import math
from typing import Any

from .metrics import BLOCK_CLASSES, DIMENSION_NAMES

RESULT_SCHEMA_ID = "odd-claude.bench-result/v1"
_MISSING = object()  # TS distinguishes a missing field (undefined) from null
DERIVATIONS = ["measured", "proxy", "unobservable"]


def _is_obj(v: Any) -> bool:
    return isinstance(v, dict)


def _finite(v: Any) -> bool:
    return isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v)


def _integer(v: Any) -> bool:
    return (isinstance(v, int) and not isinstance(v, bool)) or (isinstance(v, float) and math.isfinite(v) and v.is_integer())


def _check_metrics(m: Any, at: str, errs: list[str]) -> None:
    if not _is_obj(m):
        errs.append(f"{at}: expected an object")
        return
    for name in DIMENSION_NAMES:
        d = m.get(name)
        if not _is_obj(d):
            errs.append(f"{at}.{name}: expected a dimension object")
            continue
        if d.get("derivation") not in DERIVATIONS:
            errs.append(f"{at}.{name}: derivation must be one of {'|'.join(DERIVATIONS)}")
            continue
        unobs = d["derivation"] == "unobservable"
        if unobs and d.get("value") is not None:
            errs.append(f"{at}.{name}: unobservable value must be null")
        if not unobs and not _finite(d.get("value")):
            errs.append(f"{at}.{name}: {d['derivation']} value must be a finite number")
    b = m.get("blocks")
    if not _is_obj(b) or b.get("derivation") not in DERIVATIONS:
        errs.append(f"{at}.blocks: expected {{value,derivation}}")
    else:
        bad = b.get("value") is not None if b["derivation"] == "unobservable" else (not _is_obj(b.get("value")) or not all(_integer(b["value"].get(c)) for c in BLOCK_CLASSES))
        if bad:
            errs.append(f"{at}.blocks: value must be null when unobservable, else counts for {','.join(BLOCK_CLASSES)}")
    lat = m.get("latency")
    if not _is_obj(lat):
        errs.append(f"{at}.latency: expected an object")
        return
    for op, s in lat.items():
        for k in ("samples", "median_ms", "p95_ms"):
            if not _is_obj(s) or not _finite(s.get(k)):
                errs.append(f"{at}.latency.{op}.{k}: expected a finite number")


def _string_list_ok(v: Any) -> bool:
    return isinstance(v, list) and all(isinstance(d, str) and d != "" for d in v)


def validate_result(x: Any) -> list[str]:
    """Returns a list of `path: message` problems; empty means valid."""
    errs: list[str] = []
    if not _is_obj(x):
        return ["result: expected an object"]
    if x.get("schema") != RESULT_SCHEMA_ID:
        errs.append(f"schema: expected {RESULT_SCHEMA_ID}")
    meta = x.get("meta")
    if not _is_obj(meta):
        errs.append("meta: expected an object")
    else:
        if meta.get("subject") not in ("odd", "oracle"):
            errs.append("meta.subject: expected odd|oracle")
        for k in ("node", "commit", "started_at"):
            if not isinstance(meta.get(k), str) or meta[k] == "":
                errs.append(f"meta.{k}: expected a non-empty string")
        if "repeats" in meta and not (_integer(meta["repeats"]) and meta["repeats"] >= 1):
            errs.append("meta.repeats: expected an integer >= 1")
        binary = meta.get("binary")
        if not _is_obj(binary) or not isinstance(binary.get("path"), str) or not isinstance(binary.get("version"), str):
            errs.append("meta.binary: expected {path,version}")
        osv = meta.get("os")
        if not _is_obj(osv) or not all(isinstance(osv.get(k), str) for k in ("platform", "arch", "release")):
            errs.append("meta.os: expected {platform,arch,release}")
    counts = {"passed": 0, "failed": 0, "unsupported": 0}
    journeys = x.get("journeys")
    if not isinstance(journeys, list):
        errs.append("journeys: expected an array")
    else:
        ids: set[str] = set()
        for i, row in enumerate(journeys):
            at = f"journeys[{i}]"
            if not _is_obj(row):
                errs.append(f"{at}: expected an object")
                continue
            rid = row.get("id")
            if not isinstance(rid, str) or rid == "":
                errs.append(f"{at}.id: expected a non-empty string")
            elif rid in ids:
                errs.append(f"{at}.id: duplicate {rid}")
            else:
                ids.add(rid)
            st = row.get("status")
            if st not in ("passed", "failed", "unsupported"):
                errs.append(f"{at}.status: expected passed|failed|unsupported")
                continue
            counts[st] += 1
            if "divergence" in row and not _string_list_ok(row["divergence"]):
                errs.append(f"{at}.divergence: expected an array of non-empty strings")
            if "not_comparable" in row and not _string_list_ok(row["not_comparable"]):
                errs.append(f"{at}.not_comparable: expected an array of non-empty strings")
            if st == "unsupported":
                if not isinstance(row.get("reason"), str) or row["reason"] == "":
                    errs.append(f"{at}.reason: required for unsupported rows")
                if row.get("metrics", _MISSING) is not None:
                    errs.append(f"{at}.metrics: must be null for unsupported rows")
                if row.get("outcome", _MISSING) is not None:
                    errs.append(f"{at}.outcome: must be null for unsupported rows")
            else:
                if not _is_obj(row.get("outcome")):
                    errs.append(f"{at}.outcome: expected an object")
                if row.get("metrics") is None:
                    errs.append(f"{at}.metrics: required for {st} rows")
                else:
                    _check_metrics(row["metrics"], f"{at}.metrics", errs)
    agg = x.get("aggregate")
    if not _is_obj(agg):
        errs.append("aggregate: expected an object")
    else:
        c = agg.get("counts")
        if not _is_obj(c) or any(c.get(k) != counts[k] for k in ("passed", "failed", "unsupported")):
            errs.append("aggregate.counts: must equal the journey status counts")
        if agg.get("metrics", _MISSING) is not None:
            _check_metrics(agg.get("metrics"), "aggregate.metrics", errs)
    return errs
