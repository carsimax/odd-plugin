"""Copy of every Claude-dir file before the installer changes it (port of v9 installer/backup.ts)."""
import os
import re
import shutil
import stat
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone

from ..lib.js import js_stringify
from .manifest import read_manifest, sha256, write_manifest
from .paths import InstallPaths, locale_key


@dataclass
class BackupInfo:
    id: str
    dir: str
    #: Paths relative to the Claude dir (posix separators).
    files: list[str]


def _rel_under(root: str, abs_path: str) -> str:
    rel = os.path.relpath(abs_path, root)
    if rel == "." or rel.split(os.sep)[0] == ".." or rel.startswith(os.sep):
        raise ValueError(f"{abs_path} is outside {root}")
    return rel


def _new_backup_dir(backups_dir: str) -> str:
    t = datetime.now(timezone.utc)
    base = re.sub(r"[:.]", "-", t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z")
    i = 0
    while True:
        d = os.path.join(backups_dir, base if i == 0 else f"{base}-{i}")
        if not os.path.exists(d):
            return d
        i += 1


def _copy(src: str, dest: str) -> None:
    """v9 `copyFileSync` keeps the source mode (also onto an existing destination)."""
    shutil.copyfile(src, dest)
    shutil.copymode(src, dest)


def _is_file(p: str) -> bool:
    try:
        return stat.S_ISREG(os.lstat(p).st_mode)
    except OSError:
        return False


def backup_files(paths: InstallPaths, abs_paths: Sequence[str]) -> str | None:
    """Copies each existing target into backups/<timestamp>/<relPath>. Returns the dir, or None when nothing existed."""
    rels = [(a, _rel_under(paths.claude_dir, a)) for a in abs_paths]
    existing = [(a, r) for a, r in rels if os.path.exists(a) and _is_file(a)]
    if not existing:
        return None
    d = _new_backup_dir(paths.backups_dir)
    for a, r in existing:
        dest = os.path.join(d, r)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        _copy(a, dest)
    return d


def _walk(d: str, base: str | None = None) -> list[str]:
    base = base or d
    out: list[str] = []
    for e in sorted(os.scandir(d), key=lambda e: e.name):
        out.extend(_walk(e.path, base) if e.is_dir(follow_symlinks=False) else [os.path.relpath(e.path, base).replace(os.sep, "/")])
    return out


def list_backups(paths: InstallPaths) -> list[BackupInfo]:
    """Oldest first."""
    if not os.path.exists(paths.backups_dir):
        return []
    infos = [BackupInfo(e.name, e.path, sorted(_walk(e.path), key=lambda s: s.encode("utf-16-be"))) for e in os.scandir(paths.backups_dir) if e.is_dir(follow_symlinks=False)]
    return sorted(infos, key=lambda b: locale_key(b.id))


def restore_backup(paths: InstallPaths, id: str) -> list[str]:
    """Backs up the live files it overwrites, copies every file of the backup back under the Claude dir, and re-hashes restored paths in the manifest. Returns the restored relative paths."""
    info = next((b for b in list_backups(paths) if b.id == id), None)
    if info is None:
        raise ValueError(f"unknown backup {js_stringify(id)}")
    backup_files(paths, [os.path.join(paths.claude_dir, r) for r in info.files])
    for rel in info.files:
        dest = os.path.join(paths.claude_dir, rel)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        _copy(os.path.join(info.dir, rel), dest)
    manifest = read_manifest(paths.manifest_path)
    tracked = [r for r in info.files if r in manifest["files"]] if manifest else []
    if manifest and tracked:
        for rel in tracked:
            with open(os.path.join(paths.claude_dir, rel), "rb") as f:
                manifest["files"][rel] = sha256(f.read())
        write_manifest(paths.manifest_path, manifest)
    return info.files
