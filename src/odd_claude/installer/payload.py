"""Release payload staging (port of v9 installer/payload.ts): versions/<v> is built beside the target and renamed in; `current` is swapped atomically.
v10 adds the interpreter: after the payload lands, `versions/<v>/venv` is created with `uv venv` and the wheel (built by `uv build --wheel`
from a source tree, or a prebuilt release wheel) is installed into it. The venv is not part of the payload tree (never compared, never staged)."""
import glob
import os
import posixpath
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from ..lib.js import js_stringify
from .manifest import sha256
from .paths import InstallPaths
from .placeholders import resolve_placeholders

#: What a release carries, relative to the source root. The hooks and the MCP server run from the wheel installed in the venv.
PAYLOAD_ITEMS = ("agents", "workflows", "skills", "claude-md", "rules", "output-styles", "support", "hooks", "statusline")
#: Payload dirs whose text is read straight from `current` by the model, so placeholders are resolved when staging.
_RESOLVED_AT_STAGE = {"support"}
VENV_DIR = "venv"


@dataclass
class PayloadFile:
    data: bytes
    mode: int


#: Payload-relative posix path -> file.
PayloadTree = dict[str, PayloadFile]


def _parse_int(s: str) -> int:
    """JS `Number.parseInt(s, 10) || 0`."""
    m = re.match(r"\s*([+-]?[0-9]+)", s)
    return int(m.group(1)) if m else 0


def compare_versions(a: str, b: str) -> int:
    """Semver compare without dependencies: numeric core, a prerelease ranks below its release. Returns -1, 0 or 1."""

    def split(v: str) -> tuple[list[int], list[str]]:
        parts = re.sub(r"^v", "", v, count=1).split("+")[0].split("-")
        return [_parse_int(n) for n in parts[0].split(".")], (("-".join(parts[1:])).split(".") if len(parts) > 1 else [])

    xc, xp = split(a)
    yc, yp = split(b)
    for i in range(max(len(xc), len(yc))):
        d = (xc[i] if i < len(xc) else 0) - (yc[i] if i < len(yc) else 0)
        if d != 0:
            return 1 if d > 0 else -1
    if not xp and not yp:
        return 0
    if not xp:
        return 1
    if not yp:
        return -1
    for i in range(max(len(xp), len(yp))):
        p = xp[i] if i < len(xp) else None
        q = yp[i] if i < len(yp) else None
        if p == q:
            continue
        if p is None:
            return -1
        if q is None:
            return 1
        pn, qn = re.fullmatch(r"[0-9]+", p) is not None, re.fullmatch(r"[0-9]+", q) is not None
        if pn and qn:
            return 1 if int(p) > int(q) else -1
        if pn != qn:
            return -1 if pn else 1
        return 1 if p > q else -1
    return 0


_VERSION_RE = re.compile(r"[0-9A-Za-z][0-9A-Za-z._+-]*")


def assert_version(version: str) -> None:
    if not _VERSION_RE.fullmatch(version) or ".." in version:
        raise ValueError(f"invalid version {js_stringify(version)}")


def rm_rf(path: str) -> None:
    """`rmSync(path, {recursive, force})`: a link or file is unlinked, a dir removed with its content, a missing path ignored."""
    if os.path.islink(path) or os.path.isfile(path):
        os.unlink(path)
    elif os.path.isdir(path):
        shutil.rmtree(path)


def read_tree(d: str, base: str | None = None, out: PayloadTree | None = None, skip: Sequence[str] = ()) -> PayloadTree:
    """Regular files under `d` (symlinks and specials skipped), keyed by posix path relative to `base`. `skip` names top-level entries to leave out."""
    base = base or d
    out = {} if out is None else out
    for e in sorted(os.scandir(d), key=lambda e: e.name):
        if d == base and e.name in skip:
            continue
        if e.is_dir(follow_symlinks=False):
            read_tree(e.path, base, out)
        elif e.is_file(follow_symlinks=False):
            with open(e.path, "rb") as f:
                out["/".join(os.path.relpath(e.path, base).split(os.sep))] = PayloadFile(f.read(), os.stat(e.path).st_mode & 0o777)
    return out


def collect_payload(source_root: str, paths: InstallPaths) -> PayloadTree:
    """The files a stage would write for `source_root`, with staging-time placeholders already resolved."""
    tree: PayloadTree = {}
    for item in PAYLOAD_ITEMS:
        abs_ = os.path.join(source_root, item)
        if not os.path.exists(abs_):
            continue
        if os.path.isdir(abs_):
            for rel, f in read_tree(abs_).items():
                tree[f"{item}/{rel}"] = f
        else:
            with open(abs_, "rb") as fh:
                tree[item] = PayloadFile(fh.read(), os.stat(abs_).st_mode & 0o777)
    if not tree:
        raise ValueError(f"no payload found under {source_root}")
    for rel, f in list(tree.items()):
        if rel.split("/")[0] in _RESOLVED_AT_STAGE and rel.endswith(".md"):
            text = resolve_placeholders(f.data.decode("utf-8", "replace"), {"root": paths.current_link, "data": paths.data_dir})
            tree[rel] = PayloadFile(text.encode("utf-8"), f.mode)
    return tree


def same_tree(a: PayloadTree, b: PayloadTree) -> bool:
    if len(a) != len(b):
        return False
    return all((o := b.get(rel)) is not None and sha256(o.data) == sha256(f.data) for rel, f in a.items())


def _tmp_name(d: str, label: str) -> str:
    return os.path.join(d, f".{label}.tmp-{os.getpid()}-{secrets.token_hex(4)}")


def payload_would_change(source_root: str, paths: InstallPaths, version: str) -> bool:
    """True when staging `version` from `source_root` would write something (absent or different content)."""
    assert_version(version)
    d = os.path.join(paths.versions_dir, version)
    return not os.path.exists(d) or not same_tree(collect_payload(source_root, paths), read_tree(d, skip=(VENV_DIR,)))


def switch_current(paths: InstallPaths, version: str) -> None:
    """Atomically points `current` at versions/<version> (relative link, temp symlink + rename)."""
    assert_version(version)
    if not os.path.exists(os.path.join(paths.versions_dir, version)):
        raise ValueError(f"version {version} is not staged")
    if os.path.exists(paths.current_link) and not os.path.islink(paths.current_link):
        raise ValueError(f"{paths.current_link} exists and is not a symlink")
    tmp = _tmp_name(paths.odd_home, "current")
    os.symlink(os.path.join("versions", version), tmp)
    try:
        os.rename(tmp, paths.current_link)
    except BaseException:
        if os.path.lexists(tmp):
            os.unlink(tmp)
        raise


Runner = Callable[[Sequence[str]], None]


def run_cmd(cmd: Sequence[str]) -> None:
    """The real subprocess runner (injected away in unit tests). Raises with the tail of stderr on a non-zero exit."""
    r = subprocess.run(list(cmd), capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"{cmd[0]} {cmd[1] if len(cmd) > 1 else ''} failed (exit {r.returncode}): {(r.stderr or r.stdout).strip()[-2000:]}")


@dataclass
class VenvSpec:
    """How to build `versions/<v>/venv`. Give `wheel` (a prebuilt release wheel) or `wheel_source` (a tree with pyproject.toml; built with `uv build --wheel`)."""

    wheel: str | None = None
    wheel_source: str | None = None
    run: Runner = field(default=run_cmd)
    #: Interpreter for `uv venv --python`; defaults to the running minor version, which satisfies requires-python by construction.
    python: str | None = None


def build_wheel(source_root: str, out_dir: str, run: Runner = run_cmd) -> str:
    """`uv build --wheel` from `source_root`; returns the single wheel path."""
    run(["uv", "build", "--wheel", "--out-dir", out_dir, source_root])
    wheels = glob.glob(os.path.join(out_dir, "*.whl"))
    if len(wheels) != 1:
        raise RuntimeError(f"uv build produced {len(wheels)} wheels in {out_dir}; expected 1")
    return wheels[0]


def venv_ready(version_dir: str) -> bool:
    return os.path.exists(os.path.join(version_dir, VENV_DIR, "bin", "python"))


def install_venv(version_dir: str, spec: VenvSpec) -> None:
    """Creates `<version_dir>/venv` with `uv venv` and installs the wheel. A half-made venv is replaced."""
    if not spec.wheel and not spec.wheel_source:
        raise ValueError("a venv needs a wheel or a wheel source")
    venv = os.path.join(version_dir, VENV_DIR)
    rm_rf(venv)
    scratch = tempfile.mkdtemp(prefix="odd-wheel-")
    try:
        wheel = spec.wheel or build_wheel(spec.wheel_source, scratch, spec.run)  # type: ignore[arg-type]
        spec.run(["uv", "venv", "--python", spec.python or f"{sys.version_info.major}.{sys.version_info.minor}", venv])
        spec.run(["uv", "pip", "install", "--python", os.path.join(venv, "bin", "python"), wheel])
    except BaseException:
        rm_rf(venv)
        raise
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


@dataclass
class StageResult:
    version_dir: str
    changed: bool
    venv_built: bool = False


def stage_payload(source_root: str, paths: InstallPaths, version: str, venv: VenvSpec | None = None) -> StageResult:
    """Stages the payload as versions/<version> (idempotent), builds its venv when `venv` is given and missing, and makes it current. Older versions are kept."""
    assert_version(version)
    tree = collect_payload(source_root, paths)
    version_dir = os.path.join(paths.versions_dir, version)
    changed = not os.path.exists(version_dir) or not same_tree(tree, read_tree(version_dir, skip=(VENV_DIR,)))
    if changed:
        os.makedirs(paths.versions_dir, exist_ok=True)
        tmp = _tmp_name(paths.versions_dir, version)
        try:
            for rel, f in tree.items():
                dest = os.path.join(tmp, *rel.split("/"))
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with open(dest, "wb") as fh:
                    fh.write(f.data)
                os.chmod(dest, f.mode or 0o644)
            if os.path.exists(version_dir):
                old = _tmp_name(paths.versions_dir, f"{version}-old")
                os.rename(version_dir, old)
                os.rename(tmp, version_dir)
                shutil.rmtree(old, ignore_errors=True)
            else:
                os.rename(tmp, version_dir)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    built = False
    if venv is not None and (changed or not venv_ready(version_dir)):
        install_venv(version_dir, venv)
        built = True
    switch_current(paths, version)
    return StageResult(version_dir, changed, built)


def list_versions(paths: InstallPaths) -> list[str]:
    """Staged versions, oldest first (semver order: a prerelease ranks below its release)."""
    if not os.path.exists(paths.versions_dir):
        return []
    import functools

    names = sorted(e.name for e in os.scandir(paths.versions_dir) if e.is_dir(follow_symlinks=False) and not e.name.startswith("."))
    return sorted(names, key=functools.cmp_to_key(compare_versions))


def active_version(paths: InstallPaths) -> str | None:
    """Version `current` points at, or None when there is no (valid) link."""
    try:
        if not stat.S_ISLNK(os.lstat(paths.current_link).st_mode):
            return None
        v = posixpath.basename(os.readlink(paths.current_link))
        return v if os.path.exists(os.path.join(paths.versions_dir, v)) else None
    except OSError:
        return None
