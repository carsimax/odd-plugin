"""Managed blocks inside <claudeDir>/CLAUDE.md, fenced by `<!-- odd-claude:ID -->` ... `<!-- /odd-claude:ID -->` (port of v9 installer/claude-md.ts).
Text outside the markers is never read for meaning and never changed (D2). The ledger (manifest.blocks) maps a block id to
the hash of its inner text when we wrote it: a block is replaced or removed only when its current hash equals that hash.

Block sources: `<payload>/claude-md/<NN->name.md`, ordered by filename. The id is the filename without `.md` and without an
optional leading numeric order prefix (`10-core.md` -> `core`, `core.md` -> `core`); ids are `[a-z0-9][a-z0-9-]*` and unique.
Inner text is normalized to LF with the surrounding newlines trimmed before hashing; the file's own line ending (LF or CRLF)
is used for everything we write. DesiredBlock and BlockAction are JSON-shaped dicts (`{id, text}`, `{action, id, text?, reason?}`)."""
import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from ..lib.js import js_stringify, js_trim
from .manifest import sha256
from .paths import locale_key

CLAUDE_MD = "CLAUDE.md"
_ID_RE = re.compile(r"[a-z0-9][a-z0-9-]*")
_MARKER_RE = re.compile(r"<!--[ \t]*(/?)odd-claude:([A-Za-z0-9_-]+)[ \t]*-->")
# JS `.` excludes these line terminators.
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})([^\n\r  ]*)$")


def _normalize(s: str) -> str:
    return re.sub(r"\n+\Z", "", re.sub(r"\A\n+", "", s.replace("\r\n", "\n")))


def read_desired_blocks(payload_dir: str, resolve: Callable[[str], str]) -> list[dict[str, str]]:
    """Blocks shipped in `<payload_dir>/claude-md`, in filename order. A missing dir means none."""
    d = os.path.join(payload_dir, "claude-md")
    if not os.path.exists(d):
        return []
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    names = sorted((e.name for e in os.scandir(d) if e.is_file(follow_symlinks=False) and e.name.endswith(".md")), key=lambda s: s.encode("utf-16-be"))
    for name in names:
        id_ = re.sub(r"^[0-9]+-", "", name[:-3], count=1)
        if not _ID_RE.fullmatch(id_):
            raise ValueError(f"claude-md/{name}: block id {js_stringify(id_)} must match /^[a-z0-9][a-z0-9-]*$/")
        if id_ in seen:
            raise ValueError(f"claude-md/{name}: duplicate block id {id_}")
        seen.add(id_)
        with open(os.path.join(d, name), encoding="utf-8", errors="replace", newline="") as f:
            out.append({"id": id_, "text": _normalize(resolve(f.read()))})
    return out


@dataclass
class Found:
    start: int
    end: int
    hash: str


@dataclass
class ParsedClaudeMd:
    blocks: dict[str, Found] = field(default_factory=dict)
    #: Set when markers are duplicated, orphaned or nested: nothing is guessed, every block is a conflict.
    malformed: str | None = None


@dataclass
class _Marker:
    closing: bool
    id: str
    at: int
    len: int


def _markers_outside_fences(text: str) -> list[_Marker]:
    """Markers outside CLOSED CommonMark fenced code blocks (``` or ~~~, 3+ chars; the closing fence uses the same char and is at least as long). An unclosed fence hides nothing: its markers count as outside."""
    out: list[_Marker] = []
    fence: tuple[str, int, int, int] | None = None  # (char, length, resume offset, markers collected before it opened)
    pos = 0
    while pos < len(text):
        nl = text.find("\n", pos)
        if nl < 0:
            nl = len(text)
        line = text[pos:nl].removesuffix("\r")
        f = _FENCE_RE.match(line)
        if fence:
            if f and f.group(1)[0] == fence[0] and len(f.group(1)) >= fence[1] and js_trim(f.group(2)) == "":
                fence = None
        elif f and not (f.group(1)[0] == "`" and "`" in f.group(2)):
            fence = (f.group(1)[0], len(f.group(1)), nl + 1, len(out))
        else:
            out.extend(_Marker(m.group(1) == "/", m.group(2), pos + m.start(), len(m.group(0))) for m in _MARKER_RE.finditer(line))
        pos = nl + 1
    if fence:
        del out[fence[3]:]
        out.extend(_Marker(m.group(1) == "/", m.group(2), fence[2] + m.start(), len(m.group(0))) for m in _MARKER_RE.finditer(text[fence[2]:]))
    return out


def parse_blocks(text: str) -> ParsedClaudeMd:
    res = ParsedClaudeMd()
    open_: tuple[str, int, int] | None = None  # (id, start, inner start)
    for m in _markers_outside_fences(text):
        if not m.closing:
            if open_:
                res.malformed = res.malformed or f"marker odd-claude:{m.id} opens inside odd-claude:{open_[0]}"
            else:
                open_ = (m.id, m.at, m.at + m.len)
        elif not open_ or open_[0] != m.id:
            res.malformed = res.malformed or f"orphan closing marker odd-claude:{m.id}"
        else:
            if m.id in res.blocks:
                res.malformed = res.malformed or f"duplicate block odd-claude:{m.id}"
            res.blocks[m.id] = Found(open_[1], m.at + m.len, sha256(_normalize(text[open_[2]:m.at])))
            open_ = None
    if open_:
        res.malformed = res.malformed or f"unclosed marker odd-claude:{open_[0]}"
    return res


BlockAction = dict[str, str]


def plan_blocks(current: str | None, desired: list[dict[str, str]], owned: Mapping[str, str]) -> list[BlockAction]:
    """Same ownership semantics as plan_install_files, per block."""
    parsed = parse_blocks(current or "")
    raw_ids = {m.group(2) for m in _MARKER_RE.finditer(current or "")}

    def fenced(i: str) -> bool:
        return i in raw_ids and i not in parsed.blocks

    def bad() -> str | None:
        return f"CLAUDE.md has malformed odd-claude markers ({parsed.malformed}); kept" if parsed.malformed else None

    actions: list[BlockAction] = []
    for d in desired:
        base = {"id": d["id"], "text": d["text"]}
        cur = parsed.blocks.get(d["id"])
        reason = bad()
        if reason:
            actions.append({**base, "action": "conflict", "reason": reason})
        elif not cur and fenced(d["id"]):
            actions.append({**base, "action": "conflict", "reason": "CLAUDE.md has odd-claude markers inside a code fence"})
        elif not cur:
            actions.append({**base, "action": "create"})
        elif cur.hash == sha256(d["text"]):
            actions.append({**base, "action": "unchanged"})
        elif d["id"] not in owned:
            actions.append({**base, "action": "conflict", "reason": "block exists and was not installed by odd-claude"})
        elif cur.hash == owned[d["id"]]:
            actions.append({**base, "action": "update"})
        else:
            actions.append({**base, "action": "conflict", "reason": "block was edited since odd-claude installed it"})
    wanted = {d["id"] for d in desired}
    for id_, hash_ in sorted(owned.items(), key=lambda kv: locale_key(kv[0])):
        if id_ in wanted:
            continue
        cur = parsed.blocks.get(id_)
        reason = bad()
        if reason:
            actions.append({"action": "conflict", "id": id_, "reason": reason})
        elif not cur:
            continue
        elif cur.hash == hash_:
            actions.append({"action": "remove", "id": id_})
        else:
            actions.append({"action": "conflict", "id": id_, "reason": "no longer shipped but edited since install; kept"})
    return actions


def _eol_of(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def _render(id_: str, text: str, eol: str) -> str:
    return f"<!-- odd-claude:{id_} -->{eol}{text.replace(chr(10), eol)}{eol}<!-- /odd-claude:{id_} -->"


def _remove_block(text: str, f: Found, eol: str) -> str:
    end = f.end
    before0 = text[: f.start]
    if text.startswith(eol, end):
        end += len(eol)
    # A blank separator line after the block goes with it, unless the text before still needs it.
    if text.startswith(eol, end) and (before0 == "" or before0.endswith(eol)):
        end += len(eol)
    before = before0
    after = text[end:]
    # Undo the blank separator that insertion added when the removed block was the last thing in the file.
    # A block appended after a file without a final newline has no trailing EOL: drop the separator too, restoring the file exactly.
    if after == "" and before.endswith(eol + eol):
        before = before[: -2 * len(eol) if f.end == len(text) else -len(eol)]
    return before + after


def apply_blocks(current: str | None, actions: list[BlockAction]) -> str:
    """Applies create/update/remove to `current` and returns the new text; text outside the markers is untouched."""
    text = current or ""
    eol = _eol_of(text)
    for a in (x for x in actions if x["action"] in ("update", "remove")):
        f = parse_blocks(text).blocks.get(a["id"])
        if not f:
            continue
        text = text[: f.start] + _render(a["id"], a["text"], eol) + text[f.end:] if a["action"] == "update" else _remove_block(text, f, eol)
    created = [_render(a["id"], a["text"], eol) for a in actions if a["action"] == "create"]
    if created:
        head = text
        if js_trim(head) != "":
            head += ("" if head.endswith(eol) else eol) + ("" if head.endswith(eol + eol) else eol)
        else:
            head = ""
        # Keep a file without a final newline without one (uninstall restores it byte for byte).
        text = head + (eol + eol).join(created) + (eol if head == "" or text.endswith(eol) else "")
    return text
