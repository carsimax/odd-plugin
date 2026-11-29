"""Recognizer of executable destructive shell forms (port of gentle-shell lib/destructive-command-guard.ts).

Recognizable forms only: deliberately not a shell or SQL interpreter and not a sandbox (no expansion, script loading or remote
inspection). Pi-only parts are not ported: the YOLO temp-scratch waiver (`removalTargets`) has no consumer here.
Offsets are Python string indices; JS `$` end anchors are spelled `\\Z`, and ASCII `\\w` is spelled out."""
import re
from dataclasses import dataclass

DATABASE, FILESYSTEM, GIT = "database", "filesystem", "git"

_SEPARATORS = {";", "&&", "||", "|", "&", "\n", "(", ")"}
_HEREDOC = r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1[^\n]*\n[\s\S]*?\n\2(?=\n|\Z)"
_HEREDOC_RE = re.compile(_HEREDOC)
_TOKEN_RE = re.compile(r"""(?:"(?:\\.|[^"\\])*"|'[^']*'|\\.|[^\s;&|()'"\\])+|&&|\|\||[;&|()\n]""")
_VALUE_RE = re.compile(r"""\"((?:\\.|[^\"\\])*)\"|'([^']*)'|\\(.)""")
_ESCAPE_RE = re.compile(r"""\\([\"\\$`\n])""")
_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z_0-9]*=")
_RESERVED = {"then", "else", "elif", "do", "{", "!", "if", "while", "until"}
_WRAPPERS = ["env", "sudo", "command", "exec", "nohup", "timeout", "xargs"]
_WRAPPER_VALUE_OPTIONS = {
    "env": ["-u", "--unset", "-C", "--chdir"],
    "sudo": ["-u", "-g", "-h", "-p", "-C", "-D", "--user", "--group", "--host", "--prompt", "--chdir"],
    "timeout": ["-s", "--signal", "-k", "--kill-after"],
    "xargs": ["-n", "-I", "-P", "--max-args", "--replace", "--max-procs"],
}
_DATA_COMMANDS = {
    "grep", "egrep", "fgrep", "rg", "ag", "ack", "echo", "printf", "cat", "head", "tail", "less", "more",
    "wc", "sort", "uniq", "cut", "tr", "jq", "diff", "ls", "file", "stat",
}
_INERT_COMMANDS = {"cd", "pwd", "true", "false", "test", "[", "mkdir", "touch"}
_READ_ONLY_GIT = {"status", "log", "diff", "show", "rev-parse", "rev-list", "ls-files", "describe"}
_LITERAL_GIT = {"push", "rebase"}
_READ_ONLY_GH = {"pr": ["view", "list", "checks", "diff", "status"], "issue": ["view", "list", "status"], "run": ["view", "list"]}
_SIMPLE_SUBSTITUTION_RE = re.compile(r"""\$\(([^()'"`$\\]*)\)""")
_SQL_MASK_RE = re.compile(r"""--[^\n]*|/\*[\s\S]*?\*/|'(?:''|[^'])*'|"(?:""|[^"])*"|`(?:``|[^`])*`|\[(?:\]\]|[^\]])*\]""")
_SQL_CLIENTS = ["psql", "mysql", "mariadb", "sqlite3"]


@dataclass(slots=True)
class Token:
    value: str
    raw: str
    operator: bool
    index: int


@dataclass(slots=True)
class DestructiveMatch:
    kind: str
    trigger_index: int
    hard_deny: bool


def blank_heredocs(command: str) -> str:
    """Literal, named heredocs are data, not executable shell segments; offsets are preserved."""

    def blank(m: re.Match) -> str:
        raw = m.group(0)
        header = raw.index("\n") + 1
        return raw[:header] + " " * (len(raw) - header)

    return _HEREDOC_RE.sub(blank, command)


def _unquote(m: re.Match) -> str:
    double, single, escaped = m.group(1), m.group(2), m.group(3)
    if double is not None:
        return _ESCAPE_RE.sub(lambda e: "" if e.group(1) == "\n" else e.group(1), double)
    return single if single is not None else (escaped or "")


def tokenize(command: str, blank: bool = True) -> list[Token]:
    """Keep quoted arguments intact so harmless prose is never treated as a command."""
    if blank:
        command = blank_heredocs(command)
    return [Token(_VALUE_RE.sub(_unquote, m.group(0)), m.group(0), m.group(0) in _SEPARATORS, m.start()) for m in _TOKEN_RE.finditer(command)]


def _executable(value: str) -> str:
    return value.split("/")[-1]


def _head_cursor(segment: list[Token]) -> int:
    """Index of the executable token after reserved words, assignments and familiar wrappers."""
    cursor = 0
    while cursor < len(segment) and segment[cursor].raw == segment[cursor].value and segment[cursor].value in _RESERVED:
        cursor += 1
    while cursor < len(segment):
        value = segment[cursor].value
        if _ASSIGN_RE.match(value):
            cursor += 1
            continue
        name = _executable(value)
        if name not in _WRAPPERS:
            break
        cursor += 1
        while cursor < len(segment) and segment[cursor].value.startswith("-"):
            flag = segment[cursor].value
            cursor += 1
            if flag == "--":
                break
            if flag in _WRAPPER_VALUE_OPTIONS.get(name, []):
                cursor += 1
        if name == "timeout":
            cursor += 1
    return cursor


def _read_only_vcs_segment(segment: list[Token], cursor: int, piped_into: bool, literal: bool) -> bool:
    if piped_into or not literal or cursor != 0:
        return False
    name = segment[0].value
    if name not in ("git", "gh"):
        return False
    if any(t.value != t.raw for t in segment):
        return False
    if name == "gh":
        sub = segment[1].value if len(segment) > 1 else None
        act = segment[2].value if len(segment) > 2 else None
        return act in _READ_ONLY_GH.get(sub, [])
    index = 1
    while index < len(segment):
        if segment[index].value == "--no-pager":
            index += 1
        elif segment[index].value == "-C" and index + 1 < len(segment):
            index += 2
        else:
            break
    sub = segment[index].value if index < len(segment) else None
    return sub in _READ_ONLY_GIT or sub in _LITERAL_GIT


Ranges = list[tuple[int, int]]


def _mask_data_substitutions(command: str) -> tuple[str, Ranges] | None:
    """Replace each simple `$(...)` whose body is only data and inert commands with a same-length placeholder; None when not provably data."""
    if "$(" not in command:
        return command, []
    if "<<" in command:
        return None
    ranges: Ranges = []
    opaque = False

    def mask(m: re.Match) -> str:
        nonlocal opaque
        inner = _data_ranges(m.group(1), True)
        if inner is None:
            opaque = True
        else:
            ranges.extend((m.start() + 2 + a, m.start() + 2 + b) for a, b in inner)
        return "_" * len(m.group(0))

    masked = _SIMPLE_SUBSTITUTION_RE.sub(mask, command)
    return None if opaque or "$(" in masked else (masked, ranges)


def data_argument_ranges(command: str) -> Ranges:
    """Ranges that are plain arguments of a known data command (gentle-shell#2174): a guarded or denied pattern matching only inside
    them is prose, not an operation. Empty (every lexical match kept) when the command is opaque."""
    return _data_ranges(command) or []


def _data_ranges(original: str, nested: bool = False) -> Ranges | None:
    """None means opaque; an empty list means only inert commands."""
    subs = _mask_data_substitutions(original)
    if subs is None:
        return None
    command, sub_ranges = subs
    if re.search(r"`|[<>]\(", command):
        return None
    raw_starts = {t.index for t in tokenize(command, False) if t.raw.startswith("<<")}
    heredocs = list(_HEREDOC_RE.finditer(command))
    if any(h.start() not in raw_starts for h in heredocs):
        return None
    blanked = blank_heredocs(command)
    tokens = tokenize(command)
    covered = bytearray(len(blanked))
    for t in tokens:
        covered[t.index : t.index + len(t.raw)] = b"\x01" * len(t.raw)
    for i, ch in enumerate(blanked):
        if not covered[i] and not ch.isspace():
            return None
    ranges: Ranges = list(sub_ranges)
    start = 0
    for end in range(len(tokens) + 1):
        if end < len(tokens) and not tokens[end].operator:
            continue
        segment = tokens[start:end]
        start = end + 1
        if not segment:
            continue
        cursor = 0
        if segment[0].value == "env":
            cursor += 1
        while cursor < len(segment) and _ASSIGN_RE.match(segment[cursor].value):
            cursor += 1
        head = segment[cursor] if cursor < len(segment) else None
        if head is None and cursor > 0 and segment[0].value != "env":
            continue
        if head is None or head.value != head.raw:
            return None
        name = head.value
        if name in _INERT_COMMANDS:
            continue
        if name not in _DATA_COMMANDS:
            piped_into = False
            back = end - len(segment) - 1
            while back >= 0 and tokens[back].operator:
                piped_into = piped_into or tokens[back].raw == "|"
                back -= 1
            last = segment[-1]
            literal = "$" not in original[segment[0].index : last.index + len(last.raw)]
            if not nested and _read_only_vcs_segment(segment, cursor, piped_into, literal):
                continue
            return None
        ranges.append((head.index + len(head.raw), tokens[end].index if end < len(tokens) else len(command)))
    for h in heredocs:
        body_start = h.start() + h.group(0).index("\n") + 1
        if any(a <= h.start() < b for a, b in ranges):
            ranges.append((body_start, h.start() + len(h.group(0))))
    return ranges


def _sql_destroys(sql: str) -> bool:
    # Quoted identifiers become non-keyword atoms; comments and strings are removed.
    code = _SQL_MASK_RE.sub(lambda m: "identifier" if m.group(0)[0] in "\"`[" else " ", sql)
    for statement in code.split(";"):
        if re.match(r"^\s*(?:DROP\s+(?:TABLE|DATABASE|SCHEMA|INDEX|VIEW)\b|TRUNCATE\s+(?:TABLE\s+)?\S)", statement, re.I):
            return True
        if not re.match(r"^\s*DELETE\s+FROM\s+\S", statement, re.I):
            continue
        if not re.search(r"\bWHERE\b", statement, re.I) or re.search(r"\bWHERE\s+(?:1\s*=\s*1|TRUE)\s*\Z", statement.strip(), re.I):
            return True
    return False


def _backtick_bodies(command: str) -> list[tuple[str, int]]:
    """Bodies of backtick substitutions outside single quotes and the offset of each opening backtick; unterminated ones run nothing."""
    bodies: list[tuple[str, int]] = []
    text = blank_heredocs(command)
    quote: str | None = None
    index = 0
    while index < len(text):
        ch = text[index]
        if quote == "'":
            if ch == "'":
                quote = None
        elif ch == "\\":
            index += 1
        elif ch == "'" and quote is None:
            quote = "'"
        elif ch == '"':
            quote = None if quote == '"' else '"'
        elif ch == "`":
            end = index + 1
            while end < len(text) and text[end] != "`":
                end += 2 if text[end] == "\\" else 1
            if end >= len(text):
                break
            bodies.append((re.sub(r"\\([\\$`])", r"\1", text[index + 1 : end]), index))
            index = end
        index += 1
    return bodies


_ROOT_TARGET = re.compile(r"^(?:/(?:\*+)?\Z|\.{1,2}/?\Z|~(?:/|\Z)|\$\{?HOME\}?(?:/|\Z))")
_HEREDOC_PAYLOAD = re.compile(r"^[^\n]*<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1[^\n]*\n([\s\S]*?)\n\2(?=\n|\Z)")


def recognize_destructive_commands(command: str, depth: int = 0) -> list[DestructiveMatch]:
    if depth > 4:
        return []
    tokens = tokenize(command)
    matches: list[DestructiveMatch] = []
    previous: list[Token] = []
    previous_separator = ""
    start = 0
    for end in range(len(tokens) + 1):
        if end < len(tokens) and not tokens[end].operator:
            continue
        segment = tokens[start:end]
        cursor = _head_cursor(segment)
        head = segment[cursor] if cursor < len(segment) else None
        name = _executable(head.value if head else "")
        args = [t.value for t in segment[cursor + 1 :]]

        def add(kind: str, hard: bool = False) -> None:
            matches.append(DestructiveMatch(kind, head.index, hard))  # type: ignore[union-attr]

        def nested(payload: str, index: int) -> None:
            matches.extend(DestructiveMatch(m.kind, index, m.hard_deny) for m in recognize_destructive_commands(payload, depth + 1))

        if name in ("sh", "bash", "zsh", "dash"):
            flag = next((i for i, a in enumerate(args) if re.match(r"^-[a-z]*c[a-z]*\Z", a)), -1)
            if flag >= 0 and flag + 1 < len(args) and args[flag + 1]:
                nested(args[flag + 1], head.index)  # type: ignore[union-attr]
        if name == "eval":
            nested(" ".join(args[1:] if args[:1] == ["--"] else args), head.index)  # type: ignore[union-attr]
        if name in _SQL_CLIENTS:
            payloads = [re.sub(r"^(?:--command|--execute)=", "", a) for a in args]
            heredoc = _HEREDOC_PAYLOAD.match(command[head.index :])  # type: ignore[union-attr]
            if heredoc:
                payloads.append(heredoc.group(3))
            if previous_separator == "|" and previous and _executable(previous[0].value) in ("echo", "printf"):
                payloads.append(re.sub(r"^%s\s*", "", " ".join(t.value for t in previous[1:])))
            if any(_sql_destroys(p) for p in payloads):
                add(DATABASE)
        if name == "rm" and any(re.match(r"^-[^-]*[rR]", a) or a == "--recursive" for a in args):
            add(FILESYSTEM, any(_ROOT_TARGET.match(a) for a in args))
        if name == "find":
            if "-delete" in args:
                add(FILESYSTEM)
            i = 0
            while i < len(args):
                if args[i] not in ("-exec", "-execdir"):
                    i += 1
                    continue
                invocation = segment[cursor + i + 2 :]
                term = next((k for k, t in enumerate(invocation) if t.value in (";", "+")), -1)
                body = invocation if term < 0 else invocation[:term]
                nested(" ".join(t.raw for t in body), head.index)  # type: ignore[union-attr]
                if term < 0:
                    break
                i += term + 2
        if name == "git":
            i = 0
            while i < len(args) and args[i].startswith("-"):
                flag_ = args[i]
                i += 1
                if flag_ in ("-C", "-c", "--git-dir", "--work-tree", "--namespace"):
                    i += 1
            action = args[i] if i < len(args) else None
            flags = args[i + 1 :]
            force = any(re.match(r"^--force(?:-with-lease|=|\Z)", a) or re.match(r"^-[^-]*f", a) for a in flags)
            hard = (action == "reset" and "--hard" in flags) or (action == "clean" and force) or (action == "push" and force)
            branch_delete = action == "branch" and (any(re.match(r"^-[^-]*D", a) for a in flags) or (force and any(a == "--delete" or re.match(r"^-[^-]*d", a) for a in flags)))
            if (
                hard or branch_delete or action in ("reset", "clean", "restore", "rebase")
                or (action == "checkout" and (force or "--" in flags))
                or (action == "stash" and flags[:1] and flags[0] in ("drop", "clear"))
            ):
                add(GIT, hard)
        previous = segment
        previous_separator = tokens[end].value if end < len(tokens) else ""
        start = end + 1
    # Backtick substitutions run like `$(...)`, also inside double quotes.
    for body, index in _backtick_bodies(command):
        matches.extend(DestructiveMatch(m.kind, index, m.hard_deny) for m in recognize_destructive_commands(body, depth + 1))
    return matches
