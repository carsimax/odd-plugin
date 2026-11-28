"""MCP registration in Claude Code user scope via the `claude mcp` CLI (port of v9 installer/mcp.ts; the runner is injected, tests never run the real CLI).
We only remove servers we added (recorded in the state file); servers that already exist are never touched.
v10 difference: odd-review runs as `<oddRoot>/venv/bin/python -m odd_claude.mcp.review_server`."""
import os
import re
import shutil
import subprocess
from collections.abc import Callable, Mapping
from typing import Any, NamedTuple

from ..lib.js import js_trim
from ..lib.setup_fs import error_message
from .managed_settings import read_odd_state, write_odd_state


class RunResult(NamedTuple):
    code: int | None
    stdout: str
    stderr: str


#: `runner(cmd, args, env=None) -> RunResult`; may raise (spawn failure), which callers report instead of propagating.
McpRunner = Callable[..., RunResult]


def default_runner(cmd: str, args: list[str], env: Mapping[str, str] | None = None, timeout: float = 60) -> RunResult:
    """Real runner: `claude` resolved from PATH, env passed through (CLAUDE_CONFIG_DIR is honored by the CLI)."""
    r = subprocess.run([cmd, *args], env=None if env is None else dict(env), capture_output=True, text=True, errors="replace", timeout=timeout)
    return RunResult(r.returncode, r.stdout or "", r.stderr or "")


def _add_argv(name: str, command: list[str]) -> list[str]:
    return ["mcp", "add", "-s", "user", name, "--", *command]


def _remove_argv(name: str) -> list[str]:
    return ["mcp", "remove", "-s", "user", name]


def _wanted(odd_root: str) -> list[tuple[str, list[str]]]:
    root = re.sub(r"/+$", "", odd_root)
    return [
        ("odd-review", _add_argv("odd-review", [f"{root}/venv/bin/python", "-m", "odd_claude.mcp.review_server"])),
        ("codegraph", _add_argv("codegraph", ["codegraph", "serve", "--mcp"])),
    ]


def _run(runner: McpRunner, args: list[str], env: Mapping[str, str] | None) -> RunResult:
    try:
        return runner("claude", args, env=env)
    except Exception as err:  # noqa: BLE001
        return RunResult(None, "", error_message(err))


def _text(r: RunResult) -> str:
    return (js_trim(r.stderr) or js_trim(r.stdout) or f"exit {'null' if r.code is None else r.code}").split("\n")[0]


def _list_has(out: str, name: str) -> bool:
    """True when `claude mcp list` output has a line starting with the exact name followed by ": " (names may contain colons)."""
    return any(line.startswith(f"{name}: ") for line in out.split("\n"))


_NOT_FOUND = re.compile(r"no mcp server (named|found)", re.IGNORECASE)


def _detect(runner: McpRunner, env: Mapping[str, str] | None, name: str, list_cache: dict[str, RunResult]) -> tuple[str, str]:
    got = _run(runner, ["mcp", "get", name], env)
    if got.code == 0:
        return "exists", "already registered"
    if got.code is not None and _NOT_FOUND.search(f"{got.stdout}\n{got.stderr}"):
        return "absent", "not registered"
    if "v" not in list_cache:
        list_cache["v"] = _run(runner, ["mcp", "list"], env)
    lst = list_cache["v"]
    if lst.code != 0:
        return "unknown", f"could not detect existing servers: {_text(lst)}"
    return ("exists", "already registered") if _list_has(lst.stdout, name) else ("absent", "not registered")


def plan_mcp(runner: McpRunner, odd_root: str, env: Mapping[str, str] | None = None) -> dict[str, Any]:
    cache: dict[str, RunResult] = {}
    servers = []
    for name, argv in _wanted(odd_root):
        state, detail = _detect(runner, env, name, cache)
        servers.append({"name": name, "argv": argv, "detail": detail, "action": "skip-existing" if state == "exists" else "add" if state == "absent" else "unknown"})
    return {"servers": servers}


#: Servers retired by a release: removed on install/update only when the state records us as their owner.
RETIRED_SERVERS = ["odd-peers"]
RETIRED_DETAIL = "retired: native cross-session messaging"


def _mcp_added(state: dict[str, Any]) -> Any:
    mcp = state.get("mcp")
    return mcp.get("added") if isinstance(mcp, dict) else None


def _with_added(state: dict[str, Any], added: list[str]) -> dict[str, Any]:
    mcp = state.get("mcp") if isinstance(state.get("mcp"), dict) else {}
    return {**state, "mcp": {**mcp, "added": added}}


def _remove_legacy_peers(data_dir: str) -> None:
    p = os.path.join(data_dir, "peers")
    if os.path.islink(p):
        os.unlink(p)
    elif os.path.isdir(p):
        shutil.rmtree(p)
    elif os.path.lexists(p):
        os.unlink(p)


def apply_mcp(runner: McpRunner, odd_root: str, state_path: str, env: Mapping[str, str] | None = None, data_dir: str | None = None) -> dict[str, list[dict[str, str]]]:
    results: list[dict[str, str]] = []
    if data_dir:
        try:
            _remove_legacy_peers(data_dir)
        except Exception as err:  # noqa: BLE001
            results.append({"name": "peers-dir", "status": "failed", "detail": f"could not remove legacy peers directory: {error_message(err)}"})
    recorded_before = _mcp_added(read_odd_state(state_path))
    retire = [n for n in RETIRED_SERVERS if isinstance(recorded_before, list) and n in recorded_before]
    retired: list[str] = []
    cache: dict[str, RunResult] = {}
    for name in retire:
        if _detect(runner, env, name, cache)[0] == "absent":
            retired.append(name)
            results.append({"name": name, "status": "removed", "detail": f"{RETIRED_DETAIL} (already absent)"})
            continue
        r = _run(runner, _remove_argv(name), env)
        if r.code == 0:
            retired.append(name)
            results.append({"name": name, "status": "removed", "detail": RETIRED_DETAIL})
        elif _NOT_FOUND.search(f"{r.stdout}\n{r.stderr}"):
            retired.append(name)
            results.append({"name": name, "status": "removed", "detail": f"{RETIRED_DETAIL} (already absent)"})
        else:
            results.append({"name": name, "status": "failed", "detail": _text(r)})
    if retired:
        state = read_odd_state(state_path)
        cur = _mcp_added(state)
        write_odd_state(state_path, _with_added(state, [n for n in (cur or []) if n not in retired]))
    added: list[str] = []
    for s in plan_mcp(runner, odd_root, env)["servers"]:
        if s["action"] == "skip-existing":
            results.append({"name": s["name"], "status": "skipped", "detail": s["detail"]})
        elif s["action"] == "unknown":
            results.append({"name": s["name"], "status": "unknown", "detail": s["detail"]})
        else:
            r = _run(runner, s["argv"], env)
            if r.code == 0:
                added.append(s["name"])
                results.append({"name": s["name"], "status": "added", "detail": "registered in user scope"})
            else:
                results.append({"name": s["name"], "status": "failed", "detail": _text(r)})
    if added:
        state = read_odd_state(state_path)
        prev = _mcp_added(state)
        write_odd_state(state_path, _with_added(state, list(dict.fromkeys([*(prev if isinstance(prev, list) else []), *added]))))
    return {"results": results}


def remove_mcp(runner: McpRunner, state_path: str, env: Mapping[str, str] | None = None) -> dict[str, list[dict[str, str]]]:
    """Removes only the servers recorded as added by us (by name, so a v9 or v10 registration alike); failures are reported and the server stays recorded."""
    state = read_odd_state(state_path)
    rec = _mcp_added(state)
    recorded = rec if isinstance(rec, list) else []
    results: list[dict[str, str]] = []
    left: list[str] = []
    for name in recorded:
        r = _run(runner, _remove_argv(name), env)
        if r.code == 0:
            results.append({"name": name, "status": "removed", "detail": "removed from user scope"})
        else:
            left.append(name)
            results.append({"name": name, "status": "failed", "detail": _text(r)})
    if recorded:
        write_odd_state(state_path, _with_added(state, left))
    return {"results": results}
