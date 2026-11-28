"""Terminal title (port of v9 lib/terminal.ts): a plain OSC 0 with the project name from the session cwd, control characters stripped."""
import re

from .js import js_trim, utf16_head

_MAX_NAME = 60
_STRIP = re.compile("[\u0000-\u001f\u007f-\u009f‎‏؜  ‪-‮⁦-⁩]")

#: Empty title: the terminal falls back to its own.
CLEAR_TITLE = "\x1b]0;\x07"


def _basename(p: str) -> str:
    """node `path.basename` (POSIX): trailing slashes ignored."""
    return p.rstrip("/").rsplit("/", 1)[-1]


def _clean_name(cwd: str | None) -> str:
    if not isinstance(cwd, str):
        return ""
    return js_trim(utf16_head(_STRIP.sub("", _basename(cwd)), _MAX_NAME))


def title_sequence(cwd: str | None) -> str:
    name = _clean_name(cwd)
    return f"\x1b]0;odd-claude{'' if name == '' else f' · {name}'}\x07"
