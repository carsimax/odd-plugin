"""Skill registry (R53), port of v9 lib/skill-registry.ts: `.atl/skill-registry.md` indexes project + user + plugin skills by
trigger and path. Semantics follow the upstream registry: index not summary, skip sdd-*/_shared/skill-registry, project > user >
plugin on a name clash, empty registry when nothing is found, `.atl/.gitignore` with `*`, git-tracked targets preserved on automatic
refresh (forced refresh overrides), opt-out env, home-directory guard. Cheap to re-run: a stat-only fingerprint of every SKILL.md
short-circuits before any skill file is read. Entries and results are dataclasses; `parse_frontmatter` returns a dict with v9's keys.
shortcut: a cache file holding JSON `null` is treated as an empty cache (v9 throws a TypeError there); upgrade if parity on that matters."""
import errno
import hashlib
import json
import os
import re
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Literal

from .codegraph import truthy
from .js import JS_WS, js_json_loads, js_number_to_string, js_trim
from .root import odd_claude_root
from .state import atomic_write_file

REGISTRY_REL_PATH = ".atl/skill-registry.md"
CACHE_REL_PATH = ".atl/.skill-registry.cache.json"
NO_REGISTRY_ENV = "ODD_CLAUDE_NO_SKILL_REGISTRY"
_EXCLUDE_NAMES = {"_shared", "skill-registry", "odd-skill-registry"}
_EXCLUDE_PREFIXES = ["sdd-"]
_WS_RUN = re.compile("[" + re.escape(JS_WS) + "]+")
_KEY_LINE = re.compile(r"([A-Za-z0-9_-]+):([^\n\r  ]*)")


@dataclass
class SkillEntry:
    name: str
    path: str
    description: str
    scope: Literal["project", "user", "plugin"]


@dataclass
class PluginRoot:
    name: str
    root: str


@dataclass
class RefreshDeps:
    cwd: str
    home: str
    plugins: list[PluginRoot]
    env: Mapping[str, str | None]
    #: Git-tracked subset of `targets` (relative to cwd). May raise when git cannot answer.
    git_tracked: Callable[[str, list[str]], list[str]]
    #: Deliberate refresh: overrides the tracked-target guard; the opt-out is honoured only when not forced.
    force: bool = False


@dataclass
class RefreshResult:
    status: Literal["written", "unchanged", "skipped"]
    reason: str
    skill_count: int
    registry_path: str
    warning: str | None = None


def _join(*parts: str) -> str:
    return os.path.normpath(os.path.join(*parts))


def _basename(p: str) -> str:
    return os.path.basename(p.rstrip("/")) if p.strip("/") else ""


def parse_frontmatter(source: str) -> dict:
    text = re.sub(r"\r\n?", "\n", source)
    if not text.startswith("---\n"):
        return {}
    end = text.find("\n---", 4)
    if end == -1:
        return {}
    lines = text[4:end].split("\n")
    out: dict = {}
    i = 0
    while i < len(lines):
        m = _KEY_LINE.fullmatch(lines[i])
        i += 1
        if not m:
            continue
        value = js_trim(m.group(2))
        if value in (">", ">-", "|", "|-"):
            block: list[str] = []
            while i < len(lines) and lines[i][:1] in (" ", "\t"):
                block.append(js_trim(lines[i]))
                i += 1
            value = js_trim(" ".join(block))
        elif len(value) >= 2 and ((value[0] == '"' and value[-1] == '"') or (value[0] == "'" and value[-1] == "'")):
            value = value[1:-1]
        key = m.group(1)
        if key == "name":
            out["name"] = value
        elif key == "description":
            out["description"] = value
        elif key == "disable-model-invocation":
            out["disableModelInvocation"] = value == "true"
    return out


def _excluded(name: str) -> bool:
    bare = name[name.index(":") + 1:] if ":" in name else name
    return bare in _EXCLUDE_NAMES or any(bare.startswith(p) for p in _EXCLUDE_PREFIXES)


def _project_dirs(cwd: str) -> list[str]:
    return [_join(cwd, d) for d in ["skills", ".claude/skills", ".agents/skills", ".agent/skills", ".atl/skills", ".github/skills", ".cursor/skills", ".codex/skills", ".gemini/skills"]]


def _user_dirs(home: str) -> list[str]:
    return [_join(home, d) for d in [".claude/skills", ".agents/skills", ".config/agents/skills"]]


def _skill_files(root: str) -> list[str]:
    """SKILL.md files directly under `<root>/<dir>/` (dot-dirs and excluded names skipped), sorted (UTF-16 order like JS)."""
    try:
        names = os.listdir(root)
    except OSError:
        return []
    out: list[str] = []
    for n in sorted(names, key=lambda s: s.encode("utf-16-be", "surrogatepass")):
        if n.startswith(".") or _excluded(n):
            continue
        f = os.path.join(root, n, "SKILL.md")
        if os.path.isfile(f):
            out.append(f)
    return out


@dataclass
class _Located:
    file: str
    scope: Literal["project", "user", "plugin"]
    prefix: str


def _locate(cwd: str, home: str, plugins: list[PluginRoot]) -> tuple[list[_Located], list[str]]:
    located: list[_Located] = []
    sources: list[str] = []
    seen: set[str] = set()

    def add(d: str, scope: Literal["project", "user", "plugin"], prefix: str, label: str) -> None:
        a = os.path.abspath(d)
        if a in seen:
            return
        seen.add(a)
        files = _skill_files(a)
        if not os.path.isdir(a):
            return
        sources.append(label)
        located.extend(_Located(f, scope, prefix) for f in files)

    for d in _project_dirs(cwd):
        add(d, "project", "", d[len(cwd) + 1:])
    for d in _user_dirs(home):
        add(d, "user", "", f"~/{d[len(home) + 1:]}")
    for p in plugins:
        add(_join(p.root, "skills"), "plugin", f"{p.name}:", f"plugin {p.name}")
    return located, sources


def _mtime_ms(st: os.stat_result) -> float:
    return (st.st_mtime_ns // 10**9) * 1000 + (st.st_mtime_ns % 10**9) / 1e6  # libuv: sec * 1000 + nsec / 1e6


def _fingerprint(located: list[_Located]) -> str:
    h = hashlib.sha256()
    for loc in located:
        try:
            st = os.stat(loc.file)
            h.update(f"{loc.scope}|{loc.prefix}|{loc.file}|{js_number_to_string(_mtime_ms(st))}|{st.st_size}\n".encode())
        except OSError:
            h.update(f"{loc.file}|gone\n".encode())
    return h.hexdigest()


_RANK = {"project": 0, "user": 1, "plugin": 2}


def _read_text(path: str) -> str:
    with open(path, "rb") as f:
        return f.read().decode("utf-8", errors="replace")


def _load(located: list[_Located]) -> list[SkillEntry]:
    entries: list[SkillEntry] = []
    for loc in located:
        try:
            fm = parse_frontmatter(_read_text(loc.file))
        except OSError:
            continue
        if fm.get("disableModelInvocation"):
            continue
        bare = fm.get("name") or _basename(os.path.dirname(loc.file))
        name = f"{loc.prefix}{bare}"
        if _excluded(name):
            continue
        entries.append(SkillEntry(name, loc.file, js_trim(_WS_RUN.sub(" ", fm.get("description") or "")), loc.scope))
    # First entry wins per name after ordering project > user > plugin (stable within a scope).
    by_name: dict[str, SkillEntry] = {}
    for e in sorted(entries, key=lambda e: _RANK[e.scope]):
        by_name.setdefault(e.name, e)
    return sorted(by_name.values(), key=lambda e: e.name.encode("utf-8", "surrogatepass"))


def scan_skills(deps: RefreshDeps | None = None, *, cwd: str | None = None, home: str | None = None, plugins: list[PluginRoot] | None = None) -> tuple[list[str], list[SkillEntry]]:
    """Returns (sources, entries). Pass a `RefreshDeps` or `cwd`, `home` and `plugins` keywords."""
    if deps is not None:
        cwd, home, plugins = deps.cwd, deps.home, deps.plugins
    located, sources = _locate(str(cwd), str(home), plugins or [])
    return sources, _load(located)


def _cell(v: str) -> str:
    t = js_trim(v.replace("\n", " ").replace("|", "\\|"))
    return "—" if t == "" else t


def render_registry(cwd: str, sources: list[str], entries: list[SkillEntry]) -> str:
    return "\n".join([
        f"# Skill Registry — {_basename(cwd)}", "",
        "<!-- Disk skill registry generated by odd-claude. -->", "",
        "## Sources scanned", "", *[f"- {s}" for s in sources], "",
        "Delegator use only: the session skill list is the effective view; pass matching exact `Path` values to subagents under `## Skills to load before work` (protocol: rule `odd-skills`).", "",
        "## Skills", "", "| Skill | Trigger / description | Scope | Path |", "| --- | --- | --- | --- |",
        *[f"| `{_cell(e.name)}` | {_cell(e.description)} | {e.scope} | `{_cell(e.path)}` |" for e in entries],
        "",
    ])


def _read_optional(path: str) -> bytes | None:
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


def _ensure_atl_ignored(cwd: str) -> None:
    d = os.path.join(cwd, ".atl")
    file = os.path.join(d, ".gitignore")
    raw = _read_optional(file)
    if raw is None:
        os.makedirs(d, exist_ok=True)
        with open(file, "wb") as f:
            f.write(b"*\n")
        return
    existing = raw.decode("utf-8", errors="replace")
    rules = [t for t in (js_trim(line) for line in existing.split("\n")) if t != "" and not t.startswith("#")]
    if rules and rules[-1] == "*":
        return
    with open(file, "wb") as f:
        f.write(f"{existing}{chr(10) if existing and not existing.endswith(chr(10)) else ''}*\n".encode())


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def refresh_registry(deps: RefreshDeps) -> RefreshResult:
    cwd = os.path.abspath(deps.cwd)
    registry_path = os.path.join(cwd, REGISTRY_REL_PATH)

    def skip(reason: str, warning: str | None = None) -> RefreshResult:
        return RefreshResult("skipped", reason, 0, registry_path, warning)

    if not deps.force and truthy(deps.env.get(NO_REGISTRY_ENV)):
        return skip("opt-out")
    if cwd == os.path.abspath(deps.home) or cwd == "/":
        return skip("home-or-broad-directory")
    if not os.path.exists(cwd):
        return skip("no-cwd")

    force = deps.force is True
    if not force:
        try:
            tracked = deps.git_tracked(cwd, [REGISTRY_REL_PATH, CACHE_REL_PATH, ".atl/.gitignore"])
        except Exception:
            return skip("git-unavailable", "Skill registry automatic writes skipped: cannot verify Git tracking. Run the refresh command deliberately.")
        if len(tracked) > 0:
            return skip("tracked-target", f"Skill registry automatic writes skipped for tracked targets: {', '.join(tracked)}.")

    located, sources = _locate(cwd, deps.home, deps.plugins)
    fp = _fingerprint(located)
    cache_path = os.path.join(cwd, CACHE_REL_PATH)
    registry_bytes = _read_optional(registry_path)
    cache: dict = {}
    try:
        raw_cache = _read_optional(cache_path)
        parsed = js_json_loads("{}" if raw_cache is None else raw_cache.decode("utf-8", errors="replace"))
        cache = parsed if isinstance(parsed, dict) else {}
    except ValueError:
        pass  # corrupt cache: rebuild
    if not force and registry_bytes is not None and cache.get("fingerprint") == fp and cache.get("registry_sha256") == _sha(registry_bytes):
        return RefreshResult("unchanged", "fingerprint-unchanged", _count_rows(registry_bytes.decode("utf-8", errors="replace")), registry_path)

    entries = _load(located)
    md = render_registry(cwd, sources, entries)
    md_bytes = md.encode("utf-8")
    new_cache = json.dumps({"schema": 1, "fingerprint": fp, "registry_sha256": _sha(md_bytes)}, separators=(",", ":")) + "\n"
    registry_changed = registry_bytes != md_bytes
    old_cache = _read_optional(cache_path)
    cache_changed = old_cache is None or old_cache.decode("utf-8", errors="replace") != new_cache
    try:
        if registry_changed or cache_changed:
            _ensure_atl_ignored(cwd)
            if registry_changed:
                atomic_write_file(registry_path, md)
            if cache_changed:
                atomic_write_file(cache_path, new_cache)
    except OSError as err:
        code = errno.errorcode.get(err.errno or 0)
        if code in ("EACCES", "EPERM", "EROFS", "ENOTDIR", "EISDIR", "EEXIST"):
            return skip("storage-unavailable", f"Skill registry is unavailable: {REGISTRY_REL_PATH} is not writable ({code}).")
        raise
    return RefreshResult(
        "written" if registry_changed else "unchanged",
        ("forced" if force else "fingerprint-changed") if registry_changed else "bytes-identical",
        len(entries), registry_path,
    )


def peek_registry(cwd: str) -> dict | None:
    """Cheap read of an existing registry (no scan, no git): {"registryPath", "skillCount"}, or None when absent."""
    registry_path = os.path.join(os.path.abspath(cwd), REGISTRY_REL_PATH)
    b = _read_optional(registry_path)
    return None if b is None else {"registryPath": registry_path, "skillCount": _count_rows(b.decode("utf-8", errors="replace"))}


def _count_rows(md: str) -> int:
    return sum(1 for line in md.split("\n") if line.startswith("| `"))


def real_git_tracked(cwd: str, targets: list[str]) -> list[str]:
    """Git-tracked subset of targets; [] outside a git repository; raises when git cannot answer."""
    r = subprocess.run(["git", "ls-files", "--cached", "-z", "--", *targets], cwd=cwd, capture_output=True, timeout=3,
                       stdin=subprocess.DEVNULL, env={**os.environ, "LC_ALL": "C"})
    if r.returncode != 0:
        if "not a git repository" in r.stderr.decode("utf-8", errors="replace"):
            return []
        raise RuntimeError(f"Command failed: git ls-files (exit {r.returncode})")
    return [x for x in r.stdout.decode("utf-8", errors="replace").split("\0") if x]


def real_plugin_roots(env: Mapping[str, str | None], home: str) -> list[PluginRoot]:
    """Plugins whose skills are indexed: this install, only in plugin mode (CLAUDE_PLUGIN_ROOT set and non-empty), plus installed plugins. Fail-safe.
    A v10 install is not a plugin: the installer already copied its skills into the config skills dir, so no own row."""
    own = odd_claude_root(env)
    out = [PluginRoot("odd-claude", own)] if env.get("CLAUDE_PLUGIN_ROOT") else []
    try:
        raw = js_json_loads(_read_text(os.path.join(home, ".claude", "plugins", "installed_plugins.json")))
        plugins = raw.get("plugins") if isinstance(raw, dict) else None
        for key, installs in (plugins if isinstance(plugins, dict) else {}).items():
            first = installs[0] if isinstance(installs, list) and installs else None
            root = first.get("installPath") if isinstance(first, dict) else None
            if not isinstance(root, str) or os.path.abspath(root) == os.path.abspath(own):
                continue
            out.append(PluginRoot(key.split("@")[0], root))
    except Exception:
        pass  # no installed plugins file
    return out
