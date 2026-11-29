"""Test helpers: a fake `claude` that logs its argv and a selected environment, optionally edits the workspace, and prints canned stream-json. No model runs."""
import json
import os
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable
from typing import Any

from .install import InstallContext

# Plan keys: logFile, stdout, exitCode, edits {path: content}, sleepMs, proof {plugins?, output_style?, delegation?, agents?} ({} = behave like the real CLI would for the given argv and seeded state).
_FAKE = '''import json, os, sys, time
plan = json.loads(%(plan)r)
keys = ["HOME", "CLAUDE_CONFIG_DIR", "CLAUDE_PLUGIN_DATA", "ODD_CLAUDE_HOME", "ANTHROPIC_API_KEY", "SECRET_PARENT_VAR"]
env = {k: os.environ.get(k) for k in keys}
argv = sys.argv[1:]
# The installer's `claude mcp` calls: logged apart (with the env they ran in), never counted as a session.
if argv and argv[0] == "mcp":
    with open(plan["logFile"] + ".mcp", "a") as f:
        f.write(json.dumps({"argv": argv, "env": env}) + "\\n")
    if len(argv) > 1 and argv[1] == "get":
        sys.stderr.write("No MCP server found with name: " + argv[2] + "\\n")
        sys.exit(1)
    sys.exit(0)
delegation = None
try:
    with open(os.path.join(os.environ.get("ODD_CLAUDE_HOME") or "/nonexistent", "data", "delegation.json")) as f:
        delegation = f.read()
except OSError:
    pass
cfg = os.environ.get("CLAUDE_CONFIG_DIR")
settings = None
try:
    with open(os.path.join(cfg, "settings.json")) as f:
        settings = json.load(f)
except (OSError, ValueError, TypeError):
    pass
def ls(d):
    try:
        return sorted(os.listdir(os.path.join(cfg, d)))
    except (OSError, TypeError):
        return None
installed = {"agents": ls("agents"), "skills": ls("skills"), "claudeMd": bool(cfg) and os.path.exists(os.path.join(cfg, "CLAUDE.md")), "settings": settings is not None, "outputStyle": settings.get("outputStyle") if isinstance(settings, dict) else None}
with open(plan["logFile"], "a") as f:
    f.write(json.dumps({"argv": argv, "cwd": os.getcwd(), "env": env, "delegation": delegation, "installed": installed}) + "\\n")
pre = ""
if plan.get("proof") is not None:
    o = plan["proof"]
    # A user-level settings.json is only read under --setting-sources user.
    style = "default"
    if "--setting-sources" in argv and argv[argv.index("--setting-sources") + 1] == "user" and installed["outputStyle"]:
        style = installed["outputStyle"]
    mode = None
    if delegation:
        try:
            mode = json.loads(delegation)["data"]["mode"]
        except (ValueError, KeyError):
            pass
    init = {"type": "system", "subtype": "init", "plugins": [], "output_style": style}
    init["agents"] = [a[:-3] if a.endswith(".md") else a for a in installed["agents"]] if installed["agents"] else []
    if installed["skills"]:
        init["skills"] = installed["skills"]
    for k in ("agents", "plugins", "output_style"):
        if k in o:
            init[k] = o[k]
    lines = [init]
    dm = o["delegation"] if "delegation" in o else mode
    if dm:
        lines.append({"type": "system", "subtype": "hook_response", "hook_name": "SessionStart:startup", "output": "odd-claude session context\\nDelegation mode: " + dm + "\\nmore", "exit_code": 0})
    pre = "\\n".join(json.dumps(l) for l in lines) + "\\n"
for path, content in (plan.get("edits") or {}).items():
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(content)
if plan.get("sleepMs"):
    time.sleep(plan["sleepMs"] / 1000)
sys.stdout.write(pre + (plan.get("stdout") or ""))
sys.exit(plan.get("exitCode") or 0)
'''


def write_script(path: str, body: str) -> str:
    """An executable python script (shebang = the interpreter that runs the bench)."""
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"#!{sys.executable}\n{body}")
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def install_fake_claude(directory: str, plan: dict[str, Any]) -> str:
    return write_script(os.path.join(directory, "fake-claude"), _FAKE % {"plan": json.dumps(plan)})


def good_stream(cost: float = 0.5, denials: list[Any] | None = None) -> str:
    """stream-json of a successful run: one Agent launch, one subagent-internal launch (ignored), a result with two models."""
    lines = [
        {"type": "system", "subtype": "init"},
        {"type": "assistant", "parent_tool_use_id": None, "message": {"content": [{"type": "tool_use", "id": "t1", "name": "Agent", "input": {}}, {"type": "tool_use", "id": "t2", "name": "Read", "input": {}}]}},
        {"type": "assistant", "parent_tool_use_id": "t1", "message": {"content": [{"type": "tool_use", "id": "t3", "name": "Task", "input": {}}]}},
        {"type": "result", "subtype": "success", "is_error": False, "num_turns": 7, "duration_ms": 1234, "total_cost_usd": cost, **({"permission_denials": denials} if denials else {}), "modelUsage": {
            "claude-opus": {"inputTokens": 10, "outputTokens": 20, "cacheReadInputTokens": 30, "cacheCreationInputTokens": 40, "costUSD": 0.4},
            "claude-haiku": {"inputTokens": 1, "outputTokens": 2, "cacheReadInputTokens": 3, "cacheCreationInputTokens": 4, "costUSD": 0.1}}},
    ]
    return "\n".join(json.dumps(l) for l in lines) + "\n"


def make_task(tasks_dir: str, id_: str, **over: Any) -> None:
    """Synthetic task: shipped visible test + a hidden test; `grade` passes iff `src/value.txt` says "fixed"."""
    d = os.path.join(tasks_dir, id_)
    os.makedirs(os.path.join(d, "repo", "test"), exist_ok=True)
    os.makedirs(os.path.join(d, "hidden"), exist_ok=True)
    for rel, text in (("repo/test/visible.test.js", "// visible\n"), ("repo/README.md", "# t\n"), ("hidden/check.sh", "grep -q fixed src/value.txt\n")):
        with open(os.path.join(d, rel), "w", encoding="utf-8") as f:
            f.write(text)
    with open(os.path.join(d, "task.json"), "w", encoding="utf-8") as f:
        json.dump({"id": id_, "kind": "bugfix", "size": "small", "prompt": f"do {id_}", "grade": "sh hidden/check.sh", "timeout_s": 30, **over}, f)


def scratch() -> str:
    return tempfile.mkdtemp(prefix="odd-eval-spec-")


FAKE_INSTALL_LOG = "install-calls.jsonl"


def make_fake_install(log_dir: str, fail: bool = False) -> Callable[[InstallContext], None]:
    """A stand-in for `install_odd`: records the context it was called with (env subset, source, dirs) in <log_dir>/install-calls.jsonl and writes the installed layout
    into CLAUDE_CONFIG_DIR only (agents/odd-worker.md, settings.json with outputStyle "odd"), so a test can tell where it ran. Like the real installer it asks `claude mcp add`."""

    def install(ctx: InstallContext) -> None:
        e = ctx.env
        with open(os.path.join(log_dir, FAKE_INSTALL_LOG), "a", encoding="utf-8") as f:
            f.write(json.dumps({"CLAUDE_CONFIG_DIR": e.get("CLAUDE_CONFIG_DIR"), "ODD_CLAUDE_HOME": e.get("ODD_CLAUDE_HOME"), "HOME": e.get("HOME"), "source": ctx.source_dir, "root": ctx.dirs.root}) + "\n")
        if fail:
            raise RuntimeError("odd-claude install failed: Install files: boom")
        os.makedirs(os.path.join(e["CLAUDE_CONFIG_DIR"], "agents"), exist_ok=True)
        with open(os.path.join(e["CLAUDE_CONFIG_DIR"], "agents", "odd-worker.md"), "w", encoding="utf-8") as f:
            f.write("x\n")
        with open(os.path.join(e["CLAUDE_CONFIG_DIR"], "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"outputStyle": "odd"}, f)
        subprocess.run([ctx.claude_bin, "mcp", "add", "-s", "user", "odd-review", "--", "x"], env=dict(e), check=True, capture_output=True)

    return install
