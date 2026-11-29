"""Defensive parser of `claude -p --output-format stream-json --verbose` stdout. Any field may be missing or malformed: it becomes None, never an exception."""
import json
import math
import re
from typing import Any


def _num(v: Any) -> float | int | None:
    return v if isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v) else None


def _rec(v: Any) -> dict[str, Any] | None:
    return v if isinstance(v, dict) else None


def _counts(u: dict[str, Any]) -> dict[str, Any]:
    inp, out, cr, cc = (_num(u.get(k)) or 0 for k in ("inputTokens", "outputTokens", "cacheReadInputTokens", "cacheCreationInputTokens"))
    return {"input": inp, "output": out, "cache_read": cr, "cache_creation": cc, "total": inp + out + cr + cc}


def parse_stream(stdout: str) -> dict[str, Any]:
    out: dict[str, Any] = {
        "result_found": False, "is_error": None, "result_subtype": None, "cost_usd": None, "num_turns": None, "duration_ms": None,
        "tokens": None, "tokens_by_model": None, "subagents": 0, "observed_delegation": None, "observed_plugins": None, "observed_output_style": None,
        "observed_agents": None, "observed_skills": None, "permission_denials": None, "malformed_lines": 0,
    }
    agent_ids: set[str] = set()
    anonymous = 0
    for line in stdout.split("\n"):
        if line.strip() == "":
            continue
        try:
            msg = _rec(json.loads(line))
        except ValueError:
            msg = None
        if not msg:
            out["malformed_lines"] += 1
            continue
        if msg.get("type") == "system":
            # The SessionStart hook output arrives inside a system/hook_response message; only system messages count (an assistant quoting the line is not proof).
            m = re.search(r"Delegation mode: (full|organic)", line)
            if m and out["observed_delegation"] is None:
                out["observed_delegation"] = m.group(1)
            if msg.get("subtype") == "init":
                if isinstance(msg.get("plugins"), list):
                    out["observed_plugins"] = [s for s in ((_rec(p) or {}).get("source") for p in msg["plugins"]) if isinstance(s, str)]

                def names(v: Any) -> list[str] | None:
                    return [x for x in v if isinstance(x, str)] if isinstance(v, list) else None

                out["observed_agents"] = names(msg.get("agents")) if names(msg.get("agents")) is not None else out["observed_agents"]
                out["observed_skills"] = names(msg.get("skills")) if names(msg.get("skills")) is not None else out["observed_skills"]
                if isinstance(msg.get("output_style"), str):
                    out["observed_output_style"] = msg["output_style"]
        if msg.get("type") == "assistant" and msg.get("parent_tool_use_id") is None:
            content = (_rec(msg.get("message")) or {}).get("content")
            if isinstance(content, list):
                for b in content:
                    block = _rec(b)
                    if block and block.get("type") == "tool_use" and block.get("name") in ("Agent", "Task"):
                        if isinstance(block.get("id"), str):
                            agent_ids.add(block["id"])
                        else:
                            anonymous += 1
        elif msg.get("type") == "result":
            out["result_found"] = True
            out["is_error"] = msg["is_error"] if isinstance(msg.get("is_error"), bool) else None
            out["result_subtype"] = msg["subtype"] if isinstance(msg.get("subtype"), str) else None
            out["cost_usd"] = _num(msg.get("total_cost_usd"))
            out["num_turns"] = _num(msg.get("num_turns"))
            out["duration_ms"] = _num(msg.get("duration_ms"))
            out["permission_denials"] = len(msg["permission_denials"]) if isinstance(msg.get("permission_denials"), list) else None
            usage = _rec(msg.get("modelUsage"))
            if usage is not None:
                by_model: dict[str, Any] = {}
                total = {"input": 0, "output": 0, "cache_read": 0, "cache_creation": 0, "total": 0}
                for model, u in usage.items():
                    r = _rec(u)
                    if r is None:
                        continue
                    c = _counts(r)
                    by_model[model] = c
                    for k in total:
                        total[k] += c[k]
                out["tokens_by_model"], out["tokens"] = by_model, total
    out["subagents"] = len(agent_ids) + anonymous
    return out
