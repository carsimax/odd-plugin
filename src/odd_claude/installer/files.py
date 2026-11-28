"""Install and uninstall of the files under the Claude dir (port of v9 installer/files.ts). The ledger (manifest) decides ownership:
a file is replaced or removed only when its current hash equals the hash recorded when we wrote it."""
import os
import posixpath
import stat
from dataclasses import dataclass, field

from ..lib.state import atomic_write_file
from .backup import backup_files
from .claude_md import CLAUDE_MD, apply_blocks, parse_blocks, plan_blocks, read_desired_blocks, BlockAction
from .manifest import Manifest, ModelSelection, iso_now, read_manifest, sha256, write_manifest
from .models import agent_file_for_role, apply_agent_effort, apply_agent_model, role_coverage, role_effort
from .payload import PayloadFile, active_version, read_tree, rm_rf
from .paths import InstallPaths, locale_key
from .placeholders import resolve_placeholders


@dataclass
class FileAction:
    #: create | update | unchanged | conflict | remove
    action: str
    #: Path relative to the Claude dir (posix separators).
    rel: str
    #: Absolute target path.
    target: str
    #: Final content for create/update/unchanged.
    content: bytes | None = None
    mode: int | None = None
    reason: str | None = None


@dataclass
class FilePlan:
    actions: list[FileAction]
    warnings: list[str]
    selection: ModelSelection
    odd_version: str
    coverage: dict[str, list[str]]
    #: Managed CLAUDE.md blocks; applied to the file as it is when the plan runs.
    blocks: list[BlockAction]
    claude_md: str


@dataclass
class InstallResult:
    backup_dir: str | None
    written: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)


def _file_hash(p: str) -> str | None:
    try:
        if not stat.S_ISREG(os.lstat(p).st_mode):
            return None
        with open(p, "rb") as f:
            return sha256(f.read())
    except OSError:
        return None


def _read_claude_md(target: str) -> tuple[str | None, bool]:
    """(text, special): text is None when CLAUDE.md is absent; `special` when something other than a regular file sits there."""
    try:
        if not stat.S_ISREG(os.lstat(target).st_mode):
            return None, True
        with open(target, encoding="utf-8", errors="replace", newline="") as f:
            return f.read(), False
    except OSError:
        return None, False


def block_rel(id_: str) -> str:
    """Rel names a block in results and plans: `CLAUDE.md#<id>`."""
    return f"{CLAUDE_MD}#{id_}"


def _safe_rel(rel: str) -> bool:
    return rel != "" and not rel.startswith("/") and ".." not in rel.split("/")


def _prune_empty_dirs(claude_dir: str, file: str) -> None:
    """Removes now-empty parents of `file`, stopping at (excluding) the Claude dir."""
    d = os.path.dirname(file)
    while d.startswith(claude_dir + "/") and d != claude_dir:
        try:
            if os.listdir(d):
                return
            os.rmdir(d)
        except OSError:
            return
        d = os.path.dirname(d)


def _rm_file(p: str) -> None:
    try:
        os.unlink(p)
    except FileNotFoundError:
        pass


def _desired_files(paths: InstallPaths, selection: ModelSelection, payload_dir: str) -> tuple[dict[str, PayloadFile], list[str], list[dict[str, str]]]:
    """Desired files, from `payload_dir` (default: the `current` link), keyed by Claude-dir-relative path."""

    def resolve_text(t: str) -> str:
        return resolve_placeholders(t, {"root": paths.current_link, "data": paths.data_dir})

    def resolve(b: bytes) -> bytes:
        return resolve_text(b.decode("utf-8", "replace")).encode("utf-8")

    files: dict[str, PayloadFile] = {}
    agent_files: list[str] = []

    def d(name: str) -> str:
        return os.path.join(payload_dir, name)

    if os.path.exists(d("skills")):
        for rel, f in read_tree(d("skills")).items():
            files[f"skills/{rel}"] = PayloadFile(resolve(f.data), f.mode)
    if os.path.exists(d("rules")):
        for rel, f in read_tree(d("rules")).items():
            if rel.split("/")[-1] != ".gitkeep":
                files[f"rules/{rel}"] = PayloadFile(resolve(f.data), f.mode)
    if os.path.exists(d("agents")):
        for rel, f in read_tree(d("agents")).items():
            if "/" in rel or not rel.endswith(".md"):
                continue
            agent_files.append(rel)
            role = rel[:-3]
            text = resolve(f.data).decode("utf-8", "replace")
            model = selection["roles"].get(role)
            if model is not None and rel == agent_file_for_role(role):
                text = apply_agent_model(text, model)
                effort = role_effort(selection, role)
                if effort is not None:
                    text = apply_agent_effort(text, effort)
            files[f"agents/{rel}"] = PayloadFile(text.encode("utf-8"), f.mode)
    if os.path.exists(d("workflows")):
        for rel, f in read_tree(d("workflows")).items():
            if "/" not in rel and rel.endswith(".js"):
                files[f"workflows/{rel}"] = PayloadFile(resolve(f.data), f.mode)
    if os.path.exists(os.path.join(d("output-styles"), "odd.md")):
        t = read_tree(d("output-styles")).get("odd.md")
        if t:
            files["output-styles/odd.md"] = PayloadFile(resolve(t.data), t.mode)
    return files, agent_files, read_desired_blocks(payload_dir, resolve_text)


def plan_install_files(paths: InstallPaths, selection: ModelSelection, payload_dir: str | None = None, odd_version: str | None = None) -> FilePlan:
    manifest = read_manifest(paths.manifest_path)
    owned = manifest["files"] if manifest else {}
    files, agent_files, desired = _desired_files(paths, selection, payload_dir or paths.current_link)
    coverage = role_coverage(agent_files)
    warnings = [
        *[f"no agent file for role {r}" for r in coverage["rolesWithoutAgentFile"] if not r.startswith("review-")],
        *[f"agent file {f} has no model role" for f in coverage["unroutedAgentFiles"]],
    ]
    actions: list[FileAction] = []
    for rel, f in sorted(files.items(), key=lambda kv: locale_key(kv[0])):
        target = os.path.join(paths.claude_dir, *rel.split("/"))
        want = sha256(f.data)
        cur = _file_hash(target)
        a = FileAction("create", rel, target, f.data, f.mode)
        if cur is None and os.path.exists(target):
            a.action, a.reason = "conflict", "target exists and is not a regular file"
        elif cur is None:
            pass
        elif cur == want:
            a.action = "unchanged"
        elif rel not in owned:
            a.action, a.reason = "conflict", "file exists and was not installed by odd-claude"
        elif cur == owned[rel]:
            a.action = "update"
        else:
            a.action, a.reason = "conflict", "file was edited since odd-claude installed it"
        actions.append(a)
    for rel, hash_ in sorted(owned.items(), key=lambda kv: locale_key(kv[0])):
        if rel in files or not _safe_rel(rel):
            continue
        target = os.path.join(paths.claude_dir, *rel.split("/"))
        cur = _file_hash(target)
        if cur is None:
            continue
        actions.append(FileAction("remove", rel, target) if cur == hash_ else FileAction("conflict", rel, target, reason="no longer shipped but edited since install; kept"))
    claude_md = os.path.join(paths.claude_dir, CLAUDE_MD)
    md_text, md_special = _read_claude_md(claude_md)
    owned_blocks = manifest.get("blocks") or {} if manifest else {}
    if md_special:
        raw: list[BlockAction] = [
            *[{"action": "conflict", "id": x["id"], "text": x["text"]} for x in desired],
            *[{"action": "conflict", "id": i} for i in owned_blocks if not any(x["id"] == i for x in desired)],
        ]
        blocks = [{**b, "reason": "CLAUDE.md exists and is not a regular file"} for b in raw]
    else:
        blocks = plan_blocks(md_text, desired, owned_blocks)
    malformed = next((b for b in blocks if b.get("reason", "").startswith("CLAUDE.md has malformed odd-claude markers")), None)
    if malformed:
        warnings.append(malformed["reason"])
    return FilePlan(actions, warnings, selection, odd_version or active_version(paths) or "unknown", coverage, blocks, claude_md)


def apply_install_files(paths: InstallPaths, plan: FilePlan) -> InstallResult:
    """Backs up what it overwrites or removes, writes create/update, skips conflicts, then rewrites the ledger."""
    prev = read_manifest(paths.manifest_path)
    touched = [a.target for a in plan.actions if a.action in ("update", "remove")]
    md_changes = any(b["action"] in ("create", "update", "remove") for b in plan.blocks)
    if md_changes:
        touched.append(plan.claude_md)
    result = InstallResult(backup_files(paths, touched))
    files: dict[str, str] = {}
    for a in plan.actions:
        if a.action in ("create", "update"):
            atomic_write_file(a.target, a.content, a.mode or 0o644)
            result.written.append(a.rel)
            files[a.rel] = sha256(a.content)
        elif a.action == "unchanged":
            files[a.rel] = sha256(a.content)
        elif a.action == "remove":
            _rm_file(a.target)
            _prune_empty_dirs(paths.claude_dir, a.target)
            result.removed.append(a.rel)
        else:
            result.conflicts.append(a.rel)
            old = prev["files"].get(a.rel) if prev else None
            if old is not None:
                files[a.rel] = old
    blocks: dict[str, str] = {}
    if md_changes:
        cur = _read_claude_md(plan.claude_md)[0]
        nxt = apply_blocks(cur, plan.blocks)
        if nxt.strip() == "":
            _rm_file(plan.claude_md)
        else:
            atomic_write_file(plan.claude_md, nxt, 0o644)
    for b in plan.blocks:
        if b["action"] in ("create", "update"):
            result.written.append(block_rel(b["id"]))
            blocks[b["id"]] = sha256(b["text"])
        elif b["action"] == "unchanged":
            blocks[b["id"]] = sha256(b["text"])
        elif b["action"] == "remove":
            result.removed.append(block_rel(b["id"]))
        else:
            result.conflicts.append(block_rel(b["id"]))
            old = (prev.get("blocks") or {}).get(b["id"]) if prev else None
            if old is not None:
                blocks[b["id"]] = old
    manifest: Manifest = {"version": 1, "oddVersion": plan.odd_version, "installedAt": iso_now(), "files": files, **({"blocks": blocks} if blocks else {}), "models": plan.selection}  # type: ignore[typeddict-item]
    write_manifest(paths.manifest_path, manifest)
    return result


@dataclass
class UninstallAction:
    #: remove | keep | missing
    action: str
    rel: str
    target: str
    reason: str | None = None


@dataclass
class UninstallFilesPlan:
    actions: list[UninstallAction]


@dataclass
class UninstallResult:
    removed: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)


def plan_uninstall_files(paths: InstallPaths) -> UninstallFilesPlan:
    manifest = read_manifest(paths.manifest_path)
    actions: list[UninstallAction] = []
    for rel, hash_ in sorted((manifest["files"] if manifest else {}).items(), key=lambda kv: locale_key(kv[0])):
        if not _safe_rel(rel):
            continue
        target = os.path.join(paths.claude_dir, *posixpath.normpath(rel).split("/"))
        cur = _file_hash(target)
        if cur is None:
            actions.append(UninstallAction("missing", rel, target))
        elif cur == hash_:
            actions.append(UninstallAction("remove", rel, target))
        else:
            actions.append(UninstallAction("keep", rel, target, "file was edited since odd-claude installed it"))
    claude_md = os.path.join(paths.claude_dir, CLAUDE_MD)
    owned = sorted(((manifest.get("blocks") or {}) if manifest else {}).items(), key=lambda kv: locale_key(kv[0]))
    if owned:
        text, special = _read_claude_md(claude_md)
        parsed = parse_blocks(text or "")
        for id_, hash_ in owned:
            rel = block_rel(id_)
            cur = parsed.blocks.get(id_)
            if special:
                actions.append(UninstallAction("keep", rel, claude_md, "CLAUDE.md is not a regular file"))
            elif parsed.malformed:
                actions.append(UninstallAction("keep", rel, claude_md, f"CLAUDE.md has malformed odd-claude markers ({parsed.malformed})"))
            elif not cur:
                actions.append(UninstallAction("missing", rel, claude_md))
            elif cur.hash == hash_:
                actions.append(UninstallAction("remove", rel, claude_md))
            else:
                actions.append(UninstallAction("keep", rel, claude_md, "block was edited since odd-claude installed it"))
    return UninstallFilesPlan(actions)


def apply_uninstall_files(paths: InstallPaths, purge: bool = False) -> UninstallResult:
    """Removes hash-matching manifest files and the dirs they leave empty, `current` and `versions/`; `data/` and `backups/` only with `purge`."""
    manifest = read_manifest(paths.manifest_path)
    plan = plan_uninstall_files(paths)
    result = UninstallResult()
    left: dict[str, str] = {}
    left_blocks: dict[str, str] = {}
    md_prefix = f"{CLAUDE_MD}#"
    md_removals = [a for a in plan.actions if a.rel.startswith(md_prefix) and a.action == "remove"]
    if md_removals:
        target = os.path.join(paths.claude_dir, CLAUDE_MD)
        backup_files(paths, [target])
        nxt = apply_blocks(_read_claude_md(target)[0], [{"action": "remove", "id": a.rel[len(md_prefix):]} for a in md_removals])
        if nxt.strip() == "":
            _rm_file(target)
        else:
            atomic_write_file(target, nxt, 0o644)
    for a in plan.actions:
        if a.rel.startswith(md_prefix):
            id_ = a.rel[len(md_prefix):]
            if a.action == "remove":
                result.removed.append(a.rel)
            elif a.action == "keep":
                result.kept.append(a.rel)
                left_blocks[id_] = manifest["blocks"][id_]
        elif a.action == "remove":
            _rm_file(a.target)
            _prune_empty_dirs(paths.claude_dir, a.target)
            result.removed.append(a.rel)
        elif a.action == "keep":
            result.kept.append(a.rel)
            left[a.rel] = manifest["files"][a.rel]
    rm_rf(paths.current_link)
    rm_rf(paths.versions_dir)
    if result.kept and manifest:
        rest = {k: v for k, v in manifest.items() if k != "blocks"}
        write_manifest(paths.manifest_path, {**rest, "files": left, **({"blocks": left_blocks} if left_blocks else {})})  # type: ignore[arg-type]
    else:
        _rm_file(paths.manifest_path)
    if purge:
        rm_rf(paths.data_dir)
        rm_rf(paths.backups_dir)
        try:
            os.rmdir(paths.odd_home)
        except OSError:
            pass  # not empty (kept files still tracked, or user content): leave it
    return result
