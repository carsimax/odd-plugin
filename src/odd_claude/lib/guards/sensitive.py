"""Sensitive-path policy (port of gentle-shell lib/sensitive-paths.ts and the word-level shell guard of extensions/gentle-ai.ts).

Path inputs of Read, Write, Edit, MultiEdit, NotebookEdit, Grep and Glob, and the words of a Bash command, are matched against one list.
The shell guard is lexical and fail-open on purpose (globs, `$VAR` indirection, decoded reads, nested interpreters). The Pi desktop-folder
guard is not ported. JS `$` end anchors are spelled `\\Z`."""
import os
import re
from typing import Any

from ..js import js_trim

_ENV_PATH_PATTERN = re.compile(r"(^|/)\.env(?:\Z|[./_-])")
_ENV_FILE_NAME = re.compile(r"(^|/)\.env(?:[._-][^/]*)?\Z")
SSH_DIRECTORY_PATTERN = re.compile(r"(^|/)\.ssh(?:/|\Z)")

SENSITIVE_PATH_PATTERNS: list[re.Pattern[str]] = [
    SSH_DIRECTORY_PATTERN,
    re.compile(r"(^|/)\.credentials(?:/|\Z)"),
    re.compile(r"(^|/)library/keychains(?:/|\Z)"),
    re.compile(r"(^|/)\.aws/credentials\Z"),
    re.compile(r"(^|/)\.config/gh/hosts\.ya?ml\Z"),
    re.compile(r"(^|/)secrets(?:/|\Z)"),
    _ENV_PATH_PATTERN,
    re.compile(r"(^|/)\.(?:envrc|netrc)(?:\Z|/)"),
    re.compile(r"(^|/)auth\.json\Z"),
    re.compile(r"\.(?:pem|key|p12|pfx)\Z"),
]


def matches_sensitive_path_pattern(normalized: str) -> bool:
    """`normalized` is lowercase with forward slashes."""
    return any(p.search(normalized) for p in SENSITIVE_PATH_PATTERNS)


def is_env_file_path(normalized: str) -> bool:
    """The last component is an env file name and no other pattern denies the path (`.env.local`, not `.env/id_rsa`)."""
    return bool(_ENV_FILE_NAME.search(normalized)) and not any(p is not _ENV_PATH_PATTERN and p.search(normalized) for p in SENSITIVE_PATH_PATTERNS)


def normalize_policy_path(value: str) -> str:
    return re.sub(r"^~(?=[/\\]|\Z)", lambda _m: os.path.expanduser("~"), js_trim(value)).replace("\\", "/").lower()


def is_sensitive_path(value: str) -> bool:
    return matches_sensitive_path_pattern(normalize_policy_path(value))


_PATH_INPUT_KEYS = {"path", "paths", "file", "files", "filePath", "filePaths", "file_path", "notebook_path"}
#: Claude Code tools whose path input names the file or directory they reach.
PATH_GUARDED_TOOLS = {"Read", "Write", "Edit", "MultiEdit", "NotebookEdit", "Grep", "Glob"}


def collect_path_inputs(value: Any, key: str | None = None) -> list[str]:
    if isinstance(value, str):
        return [value] if key in _PATH_INPUT_KEYS else []
    if isinstance(value, list):
        return [p for item in value for p in collect_path_inputs(item, key)]
    if not isinstance(value, dict):
        return []
    return [p for k, v in value.items() for p in collect_path_inputs(v, k)]


_SEPARATOR_CHARS = set(";|&()<>\n\r")
_EXPOSING_COMMANDS = {
    "cat", "tac", "nl", "head", "tail", "less", "more", "bat", "strings", "xxd", "hexdump", "od", "base64",
    "grep", "egrep", "fgrep", "rg", "ag", "sed", "awk", "cut", "sort", "uniq", "paste", "column", "diff", "cmp",
    "jq", "yq", "wc", "sha256sum", "shasum", "sha1sum", "md5sum", "md5", "zcat", "zless", "gsed", "gawk", "ggrep",
    "openssl", "find", "fd", "xargs", "parallel", "gpg", "sops", "age", "ansible-vault", "printenv", "env",
    "cd", "pushd",
    "cp", "mv", "ln", "dd", "tee", "tar", "zip", "unzip", "gzip", "bzip2", "xz", "zstd", "7z", "ditto",
    "rsync", "pbcopy", "xclip", "wl-copy",
    "scp", "sftp", "curl", "wget", "http", "xh", "nc", "ncat", "socat", "ftp", "rclone", "aws", "gsutil", "gh", "git",
    "kubectl",
    "vi", "vim", "nvim", "view", "vimdiff", "nano", "emacs", "code", "cursor", "subl", "zed", "hx", "micro", "open",
    "xdg-open",
    "rm", "shred", "truncate", "unlink",
}
_SCRIPT_SYNTAX = re.compile(r"""[\s;|&<>(){}$`'"\\]""")
_LEADING_VARIABLE = re.compile(r"^\$(?:[A-Za-z_][A-Za-z0-9_]*|\{[A-Za-z_][A-Za-z0-9_]*\})")
_VARIABLE = re.compile(r"\$(?:[A-Za-z_][A-Za-z0-9_]*|\{[A-Za-z_][A-Za-z0-9_]*\})")
_SSH_WRITERS = {"install", "touch", "ssh-keygen", "ssh-copy-id", "mkdir"}


def _command_name(word: str) -> str:
    return word[word.rfind("/") + 1 :].lower()


def shell_command_segments(command: str) -> list[list[str]]:
    segments: list[list[str]] = []
    words: list[str] = []
    word = ""
    started = False

    def flush() -> None:
        nonlocal word, started
        if started:
            words.append(word)
        word, started = "", False

    def end_segment() -> None:
        nonlocal words
        flush()
        if words:
            segments.append(words)
        words = []

    n = len(command)
    i = 0
    while i < n:
        ch = command[i]
        if ch == "'":
            started = True
            closing = command.find("'", i + 1)
            word += command[i + 1 : n if closing < 0 else closing]
            i = n if closing < 0 else closing
        elif ch == '"':
            started = True
            closing = command.find('"', i + 1)
            while closing > 0 and command[closing - 1] == "\\":
                closing = command.find('"', closing + 1)
            word += command[i + 1 : n if closing < 0 else closing]
            i = n if closing < 0 else closing
        elif ch == "\\" and i + 1 < n:
            i += 1
            word += command[i]
            started = True
        elif ch in _SEPARATOR_CHARS:
            end_segment()
        elif ch.isspace():
            flush()
        else:
            word += ch
            started = True
        i += 1
    end_segment()
    return segments


def shell_command_words(command: str) -> list[str]:
    return [w for seg in shell_command_segments(command) for w in seg]


def _command_line_names(command: str) -> list[str]:
    cleaned = re.sub(r"(?<!\\)\$(?=['\"])", "", re.sub(r"\\\r?\n", "", command))
    pieces = (p for w in shell_command_words(cleaned) for p in re.split(r"[\s$()`]+", _VARIABLE.sub(" ", w)))
    return [_command_name(p) for p in pieces if p]


def find_sensitive_command_path(command: str) -> str | None:
    segments = shell_command_segments(command)
    names = _command_line_names(command)
    exposed = any(n in _EXPOSING_COMMANDS for n in names)
    sourced = any(n in (".", "source") for n in names)
    names_ssh_writer = any(n in _SSH_WRITERS for n in names)
    for words in segments:
        is_ssh_segment = _command_name(words[0]) == "ssh"
        for index, word in enumerate(words):
            path = word.replace("`", "")
            normalized = normalize_policy_path(path)
            if not matches_sensitive_path_pattern(normalized):
                continue
            is_script = bool(_SCRIPT_SYNTAX.search(_LEADING_VARIABLE.sub("", word, count=1)))
            sources_non_env = sourced and not is_env_file_path(normalized)
            is_ssh_identity = is_ssh_segment and index > 0 and words[index - 1] == "-i"
            is_ssh_write = names_ssh_writer and bool(SSH_DIRECTORY_PATTERN.search(normalized)) and not is_ssh_identity
            if index == 0 or exposed or is_script or sources_non_env or is_ssh_write:
                return path
    return None


_ANSI = re.compile(r"\x1B\[[0-?]*[ -/]*[@-~]|\x1B[@-Z\\-_]|\x9B[0-?]*[ -/]*[@-~]")
_OSC = re.compile(r"(?:\x1B\]|\x9D)[\s\S]*?(?:\x07|\x1B\\|\x9C|\Z)")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def sanitize_terminal_text(value: str) -> str:
    return _CONTROL.sub("", _ANSI.sub("", _OSC.sub("", value)))


def find_sensitive_tool_path(tool_name: str, tool_input: Any) -> str | None:
    """The first sensitive path a tool call reaches, or None: path inputs for the path tools, command words for Bash."""
    if tool_name in PATH_GUARDED_TOOLS:
        return next((p for p in collect_path_inputs(tool_input) if is_sensitive_path(p)), None)
    command = tool_input.get("command") if tool_name == "Bash" and isinstance(tool_input, dict) else None
    return find_sensitive_command_path(command) if isinstance(command, str) else None
