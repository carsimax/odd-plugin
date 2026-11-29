"""Metric model of the efficiency bench. Friction dimensions mirror the upstream bench's vocabulary under odd names; each dimension
carries how its number was obtained so a proxy can never be read as a measurement. Latency is odd-only.

Metric sets are plain dicts so a result serializes field-for-field as `odd-claude.bench-result/v1`.
A dimension is `{"value": number | None, "derivation": "measured"|"proxy"|"unobservable", "note"?}`; `value` is None (never a fabricated 0)
exactly when the derivation is `unobservable`."""
import math
from typing import Any

BLOCK_CLASSES = ("self_recovered", "in_band", "out_of_band", "by_design", "dead_end")
# Every block lands in exactly one bucket. `by_design` is a reclassification of out_of_band, never a subtraction: it still counts in the total.
DIMENSION_NAMES = ("human_prompts", "manual_tokens", "commands_to_completion", "recovery_round_trips", "model_runs", "human_surface_bytes", "git_subprocesses")

# How each metric is derived for odd's surface (MCP tools + hooks + review-mode CLI).
METRIC_DERIVATIONS: dict[str, dict[str, str]] = {
    "human_prompts": {"derivation": "measured", "how": "Journey steps whose actor is `human` (consent answers, approvals): each is one prompt the human had to act on."},
    "manual_tokens": {"derivation": "proxy", "how": "ceil(UTF-8 bytes / 4) of the text declared on human steps; no tokenizer is observable offline."},
    "commands_to_completion": {"derivation": "measured", "how": "Agent steps executed until the journey ends: one MCP tool call, hook invocation or review-mode CLI command each."},
    "blocks": {"derivation": "measured", "how": "Steps that return a block (hook deny, tool isError refusal), bucketed by the class the journey declares for it."},
    "recovery_round_trips": {"derivation": "measured", "how": "Steps that succeed immediately after a blocked step: one retry round trip each."},
    "model_runs": {"derivation": "measured", "how": "Invocations of the fake `claude` on the sandbox PATH (counting shim); no model ever runs."},
    "human_surface_bytes": {"derivation": "measured", "how": "UTF-8 bytes of what the agent/human is shown: MCP tool text results, hook stdout and text relayed by human steps."},
    "git_subprocesses": {"derivation": "measured", "how": "Invocations of `git` through the sandbox PATH shim, which counts and forwards to the real git."},
    "latency": {"derivation": "measured", "how": "Wall-clock ms per operation from process spawn to result, fresh process per sample."},
}


def jnum(n: float) -> int | float:
    """A whole float prints as an integer (as JSON.stringify does), so results stay byte-compatible with the committed baselines."""
    return int(n) if isinstance(n, float) and math.isfinite(n) and n.is_integer() else n


def round3(n: float) -> int | float:
    return jnum(math.floor(n * 1000 + 0.5) / 1000)  # Math.round semantics (half up), so rounded values match the committed baselines


def measured(value: float, note: str | None = None) -> dict[str, Any]:
    return {"value": value, "derivation": "measured", **({"note": note} if note is not None else {})}


def proxy(value: float, note: str | None = None) -> dict[str, Any]:
    return {"value": value, "derivation": "proxy", **({"note": note} if note is not None else {})}


def unobservable(note: str | None = None) -> dict[str, Any]:
    return {"value": None, "derivation": "unobservable", **({"note": note} if note is not None else {})}


def empty_blocks() -> dict[str, int]:
    return {c: 0 for c in BLOCK_CLASSES}


def add_block(b: dict[str, int], cls: str) -> None:
    if cls not in BLOCK_CLASSES:
        raise ValueError(f"unknown block class: {cls}")
    b[cls] += 1


def blocks_total(b: dict[str, int]) -> int:
    return sum(b[c] for c in BLOCK_CLASSES)


def empty_metric_set() -> dict[str, Any]:
    return {
        "human_prompts": unobservable(),
        "manual_tokens": unobservable(),
        "commands_to_completion": unobservable(),
        "blocks": {"value": None, "derivation": "unobservable"},
        "recovery_round_trips": unobservable(),
        "model_runs": unobservable(),
        "human_surface_bytes": unobservable(),
        "git_subprocesses": unobservable(),
        "latency": {},
    }


def _sorted_finite(samples: list[float]) -> list[float]:
    if len(samples) == 0:
        raise ValueError("empty sample set")
    if not all(isinstance(x, int | float) and math.isfinite(x) for x in samples):
        raise ValueError("samples must be finite numbers")
    return sorted(samples)


def percentile(samples: list[float], rank: float) -> float:
    """Nearest-rank percentile (rank in (0,100]); never mutates its input."""
    s = _sorted_finite(samples)
    if not (0 < rank <= 100):
        raise ValueError(f"rank must be in (0,100], got {rank}")
    return s[math.ceil((rank / 100) * len(s)) - 1]


def median(samples: list[float]) -> float:
    """True median: the mean of the two middle samples for even counts."""
    s = _sorted_finite(samples)
    mid = len(s) >> 1
    return s[mid] if len(s) % 2 == 1 else jnum((s[mid - 1] + s[mid]) / 2)


def summarize_latency(samples: list[float]) -> dict[str, Any]:
    return {"samples": len(samples), "median_ms": round3(median(samples)), "p95_ms": round3(percentile(samples, 95)), "samples_ms": list(samples)}


_WEAKNESS = {"measured": 0, "proxy": 1, "unobservable": 2}


def _aggregate_dimension(dims: list[dict[str, Any]]) -> dict[str, Any]:
    seen = [d for d in dims if d["value"] is not None]
    if not seen:
        return unobservable()
    weakest = "measured"
    for d in seen:
        if _WEAKNESS[d["derivation"]] > _WEAKNESS[weakest]:
            weakest = d["derivation"]
    total = sum(d["value"] for d in seen)
    if len(seen) < len(dims):
        return {"value": total, "derivation": "unobservable", "note": f"{len(seen)} of {len(dims)} journeys observable"}
    return {"value": total, "derivation": weakest}


def aggregate_metrics(sets: list[dict[str, Any]]) -> dict[str, Any]:
    """Sums observable values across rows (an unobservable row adds nothing and downgrades the derivation); latency pools raw samples."""
    out = empty_metric_set()
    if not sets:
        return out
    for name in DIMENSION_NAMES:
        out[name] = _aggregate_dimension([s[name] for s in sets])
    with_blocks = [s for s in sets if s["blocks"]["value"] is not None]
    if with_blocks:
        total = empty_blocks()
        for s in with_blocks:
            for c in BLOCK_CLASSES:
                total[c] += s["blocks"]["value"][c]
        if len(with_blocks) < len(sets):
            out["blocks"] = {"value": total, "derivation": "unobservable", "note": f"{len(with_blocks)} of {len(sets)} journeys observable"}
        else:
            out["blocks"] = {"value": total, "derivation": "proxy" if any(s["blocks"]["derivation"] == "proxy" for s in with_blocks) else "measured"}
    pooled: dict[str, list[float]] = {}
    for s in sets:
        for op, stat in s["latency"].items():
            if stat.get("samples_ms"):
                pooled[op] = [*pooled.get(op, []), *stat["samples_ms"]]
    for op, xs in pooled.items():
        out["latency"][op] = summarize_latency(xs)
    return out
