"""Pure logic of /odd-setup (port of v9 lib/setup.ts): compute a change to `permissions.defaultMode` in a settings.json text and a
human-readable diff. No filesystem access here. Write scope is exactly one key: permissions.defaultMode. Every other key is preserved.

shortcut: the bracketed parser detail in "settings file is not valid JSON (...)" is Python's message, not V8's (V8 wording varies by Node version); the rest of the line matches v9, upgrade never."""
import re
from dataclasses import dataclass
from datetime import datetime, timezone

from .js import JS_WS, js_json_loads, js_stringify

MODES = ("default", "acceptEdits", "auto", "plan", "bypassPermissions")

NO_CHANGES = "no changes"

#: Explicit risk note shown with a mode (dry run and apply).
_BYPASS_WARNING = (
    "WARNING: bypassPermissions skips every permission prompt: Claude Code runs any tool, including destructive shell commands and edits of sensitive files, without asking. "
    "odd-claude ships no hook that blocks tools: hooks stay active in this mode (observed in the Q3 spike on Claude Code 2.1.326, docs/research/open-questions.md), "
    "but none of them denies anything, so they protect nothing here and nothing else stands between a mistaken or injected instruction and your machine. "
    "Use it only in a sandbox or a disposable checkout. Undo with `/odd-setup restore`."
)

#: `\Z`, not `$`: Python's `$` also matches before a trailing newline.
BACKUP_NAME_RE = re.compile(r"settings\.[A-Za-z0-9-]+\.json\Z")
_INDENT_RE = re.compile(rf"\{{[ \t]*\r?\n([ \t]+)[^{re.escape(JS_WS)}]")


def mode_warning(mode: str) -> str | None:
    return _BYPASS_WARNING if mode == "bypassPermissions" else None


def is_mode(v: object) -> bool:
    return isinstance(v, str) and v in MODES


@dataclass
class Plan:
    ok: bool
    changed: bool = False
    before: str | None = None
    after: str = ""
    diff: str = ""
    error: str = ""


@dataclass
class Parsed:
    ok: bool
    root: dict | None = None
    error: str = ""


def is_object(v: object) -> bool:
    return isinstance(v, dict)


def parse_settings(text: str, check_permissions: bool = True) -> Parsed:
    try:
        root = js_json_loads(text)
    except ValueError as e:
        return Parsed(False, error=f"settings file is not valid JSON ({e}); refusing to touch it")
    if not isinstance(root, dict):
        return Parsed(False, error="settings file is not a JSON object; refusing to touch it")
    if check_permissions and "permissions" in root and not isinstance(root["permissions"], dict):
        return Parsed(False, error="settings `permissions` is not an object; refusing to touch it")
    return Parsed(True, root)


def current_mode(text: str | None) -> str | None:
    """Current permissions.defaultMode of a settings text, or None (absent/invalid)."""
    if text is None:
        return None
    p = parse_settings(text)
    if not p.ok:
        return None
    perms = p.root.get("permissions")
    m = perms.get("defaultMode") if isinstance(perms, dict) else None
    return m if isinstance(m, str) else None


def detect_indent(text: str) -> str | int:
    m = _INDENT_RE.match(text)
    return m.group(1) if m else 2


def stringify_settings(root: dict, indent: str | int) -> str:
    """`JSON.stringify(root, null, indent)`: a string indent is cut to 10 characters, a number to 10 spaces (js_stringify only takes a space count)."""
    unit = " " * min(indent, 10) if isinstance(indent, int) else indent[:10]
    out = js_stringify(root, 1)  # one space per level; string contents never hold a raw newline, so leading spaces are structure
    return re.sub(r"^ +", lambda m: unit * len(m.group()), out, flags=re.M) if unit != " " else out


def plan_mode_change(text: str | None, mode: str, label: str = "settings.json") -> Plan:
    """`text` is the current file content, or None when the file does not exist."""
    if not is_mode(mode):
        return Plan(False, error=f'invalid mode "{mode}"; valid modes: {", ".join(MODES)}')
    if text is None:
        after = stringify_settings({"permissions": {"defaultMode": mode}}, 2) + "\n"
        return Plan(True, True, None, after, unified_diff("", after, "/dev/null", label))
    parsed = parse_settings(text)
    if not parsed.ok:
        return Plan(False, error=parsed.error)
    root = parsed.root
    if current_mode(text) == mode:
        return Plan(True, False, text, text, NO_CHANGES)
    perms = root["permissions"] if isinstance(root.get("permissions"), dict) else {}
    perms["defaultMode"] = mode
    root["permissions"] = perms
    after = stringify_settings(root, detect_indent(text)) + ("\n" if text.endswith("\n") else "")
    return Plan(True, after != text, text, after, unified_diff(text, after, label, label))


def _lines(s: str) -> list[str]:
    if s == "":
        return []
    lines = s.split("\n")
    if lines[-1] == "":
        lines.pop()
    return lines


def unified_diff(a: str, b: str, label_a: str, label_b: str, context: int = 3) -> str:
    """Unified-style line diff (3 lines of context). Returns "no changes" when equal."""
    if a == b:
        return NO_CHANGES
    x, y = _lines(a), _lines(b)
    n, m = len(x), len(y)
    lcs = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            lcs[i][j] = lcs[i + 1][j + 1] + 1 if x[i] == y[j] else max(lcs[i + 1][j], lcs[i][j + 1])
    ops: list[tuple[str, str]] = []
    i = j = 0
    while i < n and j < m:
        if x[i] == y[j]:
            ops.append((" ", x[i]))
            i += 1
            j += 1
        elif lcs[i + 1][j] >= lcs[i][j + 1]:
            ops.append(("-", x[i]))
            i += 1
        else:
            ops.append(("+", y[j]))
            j += 1
    ops += [("-", s) for s in x[i:]]
    ops += [("+", s) for s in y[j:]]

    out = [f"--- {label_a}", f"+++ {label_b}"]
    change_idx = [k for k, o in enumerate(ops) if o[0] != " "]
    k = 0
    while k < len(change_idx):
        start = max(0, change_idx[k] - context)
        end = min(len(ops), change_idx[k] + context + 1)
        last = k
        while last + 1 < len(change_idx) and change_idx[last + 1] - context <= end:
            last += 1
            end = min(len(ops), change_idx[last] + context + 1)
        a_line = 1 + sum(1 for o in ops[:start] if o[0] != "+")
        b_line = 1 + sum(1 for o in ops[:start] if o[0] != "-")
        hunk = ops[start:end]
        a_len = sum(1 for o in hunk if o[0] != "+")
        b_len = sum(1 for o in hunk if o[0] != "-")
        out.append(f"@@ -{a_line},{a_len} +{b_line},{b_len} @@")
        out += [t + s for t, s in hunk]
        k = last + 1
    return "\n".join(out)


def backup_file_name(now: datetime) -> str:
    """Sortable, filesystem-safe backup file name: settings.20261118T170000123Z.json"""
    utc = now.astimezone(timezone.utc)
    return f"settings.{utc:%Y%m%dT%H%M%S}{utc.microsecond // 1000:03d}Z.json"
