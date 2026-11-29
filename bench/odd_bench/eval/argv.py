import json
from collections.abc import Sequence

from .isolation import is_installed_arm

# Output style the installer sets in the private settings.json (the installed arms load it through `--setting-sources user`).
ODD_OUTPUT_STYLE = "odd"
DEFAULT_TOOLS = ["Agent", "Read", "Edit", "Write", "Glob", "Grep", "Bash"]

# Native Bash sandbox (https://code.claude.com/docs/en/sandboxing.md): `sandbox.enabled` confines shell writes to the working directory and the per-user temp dir,
# `autoAllowBashIfSandboxed` runs sandboxed commands without a permission prompt, `allowUnsandboxedCommands: false` removes the unsandboxed retry and
# `failIfUnavailable` makes claude exit instead of silently running unsandboxed. Identical for every arm.
SANDBOX_SETTINGS = {"enabled": True, "autoAllowBashIfSandboxed": True, "allowUnsandboxedCommands": False, "failIfUnavailable": True}


def build_claude_argv(prompt: str, arm: str, model: str, max_turns: int, max_budget_usd: float, extra_tools: Sequence[str] | None = None) -> list[str]:
    """Argv of one `claude -p` run. Never `--bare` (the installed hooks must run) and never a permission-bypass flag."""
    tools = ",".join([*DEFAULT_TOOLS, *(extra_tools or [])])
    argv = [
        "-p", "--output-format", "stream-json", "--verbose", "--model", model, "--permission-mode", "dontAsk", "--allowedTools", tools,
        "--max-turns", str(max_turns), "--max-budget-usd", _num(max_budget_usd), "--no-session-persistence", "--setting-sources", "user" if arm == "skills" or is_installed_arm(arm) else "",
    ]
    # One --settings argument, the sandbox, for every arm. The installed arms read the rest (hooks, output style) from the private settings.json the installer wrote.
    argv += ["--settings", json.dumps({"sandbox": SANDBOX_SETTINGS}, separators=(",", ":")), prompt]
    return argv


def _num(n: float) -> str:
    return str(int(n)) if float(n).is_integer() else str(n)
