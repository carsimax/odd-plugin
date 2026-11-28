"""Explicit trust for the codegraph SessionStart warm-up (R1-001), port of v9 lib/codegraph-trust.ts. A `.codegraph/` directory
comes from the repository and proves nothing, so the warm-up needs a signal the repository cannot plant: the project path recorded
in plugin state (<dataDir>/codegraph-trust.json) by the user running the trust CLI. There is deliberately no environment signal:
a repository can set env through its `.claude/settings.json`. Default: no warm-up. Never raises (except `trust_project` and
`untrust_project` without a data dir: the explicit user action must not silently do nothing)."""
import os
from collections.abc import Mapping

from .state import StateOptions, read_plugin_state, write_plugin_state

STATE_NAME = "codegraph-trust"


def list_trusted_projects(opts: StateOptions | None = None) -> list[str]:
    try:
        p = read_plugin_state(STATE_NAME, opts).get("projects")
        return [x for x in p if isinstance(x, str)] if isinstance(p, list) else []
    except Exception:
        return []


def is_trusted_project(cwd: str, _env: Mapping[str, str | None] | None = None, opts: StateOptions | None = None) -> bool:
    return os.path.abspath(cwd) in list_trusted_projects(opts)


def trust_project(cwd: str, opts: StateOptions | None = None) -> None:
    """Raises when there is no data dir."""
    a = os.path.abspath(cwd)
    current = list_trusted_projects(opts)
    if a not in current:
        write_plugin_state(STATE_NAME, {"projects": [*current, a]}, opts)


def untrust_project(cwd: str, opts: StateOptions | None = None) -> None:
    a = os.path.abspath(cwd)
    write_plugin_state(STATE_NAME, {"projects": [p for p in list_trusted_projects(opts) if p != a]}, opts)
