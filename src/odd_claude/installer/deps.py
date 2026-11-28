"""External dependencies (Engram, codegraph): detect, plan and install behind an injected runner and a confirm callback (port of v9 installer/deps.ts).
MCP registration is not done here; apply_mcp registers the codegraph server.
v10 difference: uv and gh (the installer's own requirements) are probed too and a missing one is a manual step; npm stays an optional probe used only to offer the v9 codegraph install."""
from collections.abc import Callable, Mapping
from typing import Any

from ..lib.js import js_trim
from ..lib.setup_fs import error_message
from .mcp import McpRunner, RunResult

ENGRAM_URL = "https://github.com/Gentleman-Programming/engram"
_ENGRAM_BREW = "gentleman-programming/tap/engram"
_CODEGRAPH_PKG = "@colbymchenry/codegraph"

DepsDetected = dict[str, bool]
#: `{"name", "status": present|install|manual, "steps": [{"cmd", "args"}], "instructions"?}`
DepAction = dict[str, Any]
#: `{"name", "status": skipped|installed|declined|manual|failed, "detail"}`
DepResult = dict[str, str]


def _run(runner: McpRunner, cmd: str, args: list[str], env: Mapping[str, str] | None) -> RunResult:
    try:
        return runner(cmd, args, env=env)
    except Exception as err:  # noqa: BLE001
        return RunResult(None, "", error_message(err))


def _text(r: RunResult) -> str:
    return (js_trim(r.stderr) or js_trim(r.stdout) or f"exit {'null' if r.code is None else r.code}").split("\n")[0]


def detect_deps(runner: McpRunner, env: Mapping[str, str] | None = None) -> DepsDetected:
    def has(cmd: str, arg: str) -> bool:
        return _run(runner, cmd, [arg], env).code == 0

    return {"engram": has("engram", "version"), "codegraph": has("codegraph", "--version"), "brew": has("brew", "--version"), "npm": has("npm", "--version"), "uv": has("uv", "--version"), "gh": has("gh", "--version")}


def plan_deps(d: DepsDetected) -> list[DepAction]:
    if d["engram"]:
        engram: DepAction = {"name": "engram", "status": "present", "steps": []}
    elif d["brew"]:
        engram = {"name": "engram", "status": "install", "steps": [{"cmd": "brew", "args": ["install", _ENGRAM_BREW]}, {"cmd": "engram", "args": ["setup", "claude-code"]}]}
    else:
        engram = {"name": "engram", "status": "manual", "steps": [], "instructions": f"Homebrew was not found. Install Engram manually ({ENGRAM_URL}), then run `engram setup claude-code`."}
    if d["codegraph"]:
        codegraph: DepAction = {"name": "codegraph", "status": "present", "steps": []}
    elif d["npm"]:
        codegraph = {"name": "codegraph", "status": "install", "steps": [{"cmd": "npm", "args": ["install", "-g", _CODEGRAPH_PKG]}]}
    else:
        codegraph = {"name": "codegraph", "status": "manual", "steps": [], "instructions": f"npm was not found. Install codegraph manually with `npm install -g {_CODEGRAPH_PKG}`."}
    plan = [engram, codegraph]
    for tool, hint in (("uv", "https://docs.astral.sh/uv/"), ("gh", "https://cli.github.com/")):
        if not d[tool]:
            plan.append({"name": tool, "status": "manual", "steps": [], "instructions": f"{tool} was not found. It is required to install and update odd-claude v10; install it manually ({hint})."})
    return plan


def install_deps(runner: McpRunner, confirm: Callable[[DepAction], bool], env: Mapping[str, str] | None = None) -> list[DepResult]:
    """Runs the plan. Nothing is installed unless `confirm` returns True; failures are reported per dependency, never raised."""
    results: list[DepResult] = []
    for action in plan_deps(detect_deps(runner, env)):
        if action["status"] == "present":
            results.append({"name": action["name"], "status": "skipped", "detail": "already installed"})
            continue
        if action["status"] == "manual":
            results.append({"name": action["name"], "status": "manual", "detail": action.get("instructions", "")})
            continue
        try:
            approved = confirm(action) is True
        except Exception:  # noqa: BLE001
            approved = False
        if not approved:
            results.append({"name": action["name"], "status": "declined", "detail": "not confirmed, nothing installed"})
            continue
        failure: str | None = None
        for step in action["steps"]:
            r = _run(runner, step["cmd"], step["args"], env)
            if r.code != 0:
                failure = f"{' '.join([step['cmd'], *step['args']])}: {_text(r)}"
                break
        if failure:
            results.append({"name": action["name"], "status": "failed", "detail": failure})
        else:
            results.append({"name": action["name"], "status": "installed", "detail": "; ".join(" ".join([s["cmd"], *s["args"]]) for s in action["steps"])})
    return results
