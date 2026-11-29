"""Root of the odd-claude payload (the dir holding agents/, rules/, hooks/ ...), port of v9 lib/root.ts.
Resolution: `CLAUDE_PLUGIN_ROOT` when set and non-empty, else the module location: the Python module `<repo>/src/odd_claude/lib/root.py`
maps to `<repo>/payload`.
shortcut: assumes a source checkout layout; a wheel install has no `payload/`, upgrade when the wheel ships the payload."""
import os
import sys
from pathlib import Path
from typing import Mapping


def module_root(file: str | Path | None = None, prefix: str | Path | None = None) -> str:
    """The root derived from where this module lives; never reads the environment.
    Order: `<repo>/payload` in a source checkout; else, in an installed `<version>/venv`, the version dir that
    holds the payload; else the computed checkout path. `file`/`prefix` are injectable for tests."""
    computed = Path(file or __file__).resolve().parents[3] / "payload"
    if computed.is_dir():
        return str(computed)
    venv = Path(sys.prefix if prefix is None else prefix).resolve()
    if venv.name == "venv" and (venv.parent / "agents").is_dir() and (venv.parent / "hooks" / "hooks.json").is_file():
        return str(venv.parent)
    return str(computed)


def odd_claude_root(env: Mapping[str, str | None] | None = None) -> str:
    """Legacy: `CLAUDE_PLUGIN_ROOT` is only set by the removed plugin distribution (bench still sets it)."""
    from_env = (os.environ if env is None else env).get("CLAUDE_PLUGIN_ROOT")
    return from_env if isinstance(from_env, str) and from_env != "" else module_root()
