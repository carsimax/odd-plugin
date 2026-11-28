"""Installer layout (port of v9 installer/paths.ts). Every function takes explicit inputs so tests run against temp dirs, never the real home."""
import os
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass

from ..lib.state import data_dir_from_env


@dataclass(frozen=True)
class InstallPaths:
    claude_dir: str
    odd_home: str
    versions_dir: str
    current_link: str
    data_dir: str
    manifest_path: str
    backups_dir: str


def resolve_install_paths(env: Mapping[str, str | None], homedir: str) -> InstallPaths:
    """`claude_dir` = CLAUDE_CONFIG_DIR or <home>/.claude; `odd_home` = ODD_CLAUDE_HOME or <home>/.odd-claude."""
    claude_dir = env.get("CLAUDE_CONFIG_DIR") or os.path.join(homedir, ".claude")
    odd_home = env.get("ODD_CLAUDE_HOME") or os.path.join(homedir, ".odd-claude")
    # The runtime resolver decides the data dir, so installer and hooks always agree.
    data_dir = data_dir_from_env({**env, "ODD_CLAUDE_HOME": odd_home})
    return InstallPaths(
        claude_dir=claude_dir,
        odd_home=odd_home,
        versions_dir=os.path.join(odd_home, "versions"),
        current_link=os.path.join(odd_home, "current"),
        data_dir=data_dir,
        manifest_path=os.path.join(odd_home, "manifest.json"),
        backups_dir=os.path.join(odd_home, "backups"),
    )


_PUNCT = " _-,;:!?.'\"()[]{}@*/\\&#%`^+<=>|~$"


def locale_key(s: str) -> tuple:
    """Sort key standing in for JS `a.localeCompare(b)` (ICU root order) on installer paths and ids: punctuation < digits < letters,
    case-insensitive first, accents next, lowercase before uppercase last. shortcut: ASCII-exact, other scripts order by code point."""
    prim: list[int] = []
    marks: list[tuple[int, ...]] = []
    ter: list[int] = []
    for ch in unicodedata.normalize("NFD", s):
        if unicodedata.combining(ch):
            if marks:
                marks[-1] = (*marks[-1], ord(ch))
            continue
        low = ch.lower()
        prim.append(_PUNCT.index(ch) if ch in _PUNCT else 100 + int(ch) if ch in "0123456789" else 200 + ord(low) if len(low) == 1 else 200 + ord(ch))
        marks.append(())
        ter.append(1 if ch != low else 0)
    return (tuple(prim), tuple(marks), tuple(ter))
