"""Root of the odd-claude payload (the dir holding agents/, rules/, hooks/ ...), port of v9 lib/root.ts.
Resolution: `CLAUDE_PLUGIN_ROOT` when set and non-empty, else the module location: the Python module `<repo>/src/odd_claude/lib/root.py`
maps to `<repo>/payload`.
shortcut: assumes a source checkout layout; a wheel install has no `payload/`, upgrade when the wheel ships the payload."""
import os
from pathlib import Path
from typing import Mapping


def module_root() -> str:
    """The root derived from where this module lives; never reads the environment."""
    return str(Path(__file__).resolve().parents[3] / "payload")


def odd_claude_root(env: Mapping[str, str | None] | None = None) -> str:
    """Legacy: `CLAUDE_PLUGIN_ROOT` is only set by the removed plugin distribution (bench still sets it)."""
    from_env = (os.environ if env is None else env).get("CLAUDE_PLUGIN_ROOT")
    return from_env if isinstance(from_env, str) and from_env != "" else module_root()
