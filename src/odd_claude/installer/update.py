"""Update from GitHub Releases through an injected runner (gh, tar, uv): check, download + verify, extract, stage, roll back (port of v9 installer/update.ts).
v10 differences: the release carries a wheel + payload tarball + checksums.txt (both sha256 verified); the new version is staged as its own
`versions/<new>/` with a uv venv built from the downloaded wheel, then `current` is flipped atomically. A failure restores the previous version
by re-pointing `current` and re-running the file install from it; the previous version dir (venv included) is never restaged or touched.
`runner(cmd, args, env=None) -> RunResult` is the same shape as in mcp.py; it also runs `tar` and `uv`."""
import json
import os
import re
import shutil
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from ..lib.js import js_stringify
from ..lib.setup_fs import error_message
from .files import apply_install_files, plan_install_files
from .manifest import ModelSelection, sha256
from .managed_settings import read_odd_state, write_odd_state
from .mcp import McpRunner, RunResult, _text
from .models import write_profile_state
from .paths import InstallPaths
from .payload import VenvSpec, active_version, assert_version, compare_versions, list_versions, switch_current
from .plan import InstallOptions, RunInstallResult, run_install
from .release import CHECKSUMS_ASSET, payload_asset, release_repo, release_tag, wheel_asset

__all__ = ["compare_versions", "UPDATE_TTL_MS", "check_latest", "download_release", "extract_payload", "run_update", "rollback", "UpdateResult", "RollbackResult"]

UPDATE_TTL_MS = 6 * 3600_000

GH_HINT = "Install the GitHub CLI (https://cli.github.com) and run `gh auth login` (the repository is private)."


def _run(runner: McpRunner, cmd: str, args: list[str], env: Mapping[str, str | None] | None = None) -> RunResult:
    try:
        return runner(cmd, args, env=env)
    except Exception as err:  # noqa: BLE001
        return RunResult(None, "", error_message(err))


def _now_ms() -> int:
    return int(time.time() * 1000)


def check_latest(runner: McpRunner, env: Mapping[str, str | None], state_path: str | None = None, force: bool = False, now: Callable[[], float] | None = None) -> dict[str, Any]:
    """Latest release via `gh release view`. A successful result is cached in settings-state.json (`update` key) for 6h.
    Returns `{ok: True, version, assets}` or `{ok: False, error}`."""
    repo = release_repo(env)
    t = (now or _now_ms)()
    if state_path and not force:
        c = read_odd_state(state_path).get("update")
        if (
            isinstance(c, dict) and c.get("repo") == repo and isinstance(c.get("checkedAt"), (int, float)) and not isinstance(c.get("checkedAt"), bool)
            and 0 <= t - c["checkedAt"] < UPDATE_TTL_MS and isinstance(c.get("version"), str) and isinstance(c.get("assets"), list)
        ):
            return {"ok": True, "version": c["version"], "assets": c["assets"]}
    r = _run(runner, "gh", ["release", "view", "--repo", repo, "--json", "tagName,assets"], env)
    if r.code != 0:
        return {"ok": False, "error": f"could not check releases of {repo}: {_text(r)}. {GH_HINT}"}
    try:
        j = json.loads(r.stdout)
        tag = j.get("tagName")
        version = re.sub(r"^v", "", "" if tag is None else str(tag), count=1)
        assert_version(version)
        assets = [str(a.get("name")) for a in (j.get("assets") or [])]
    except Exception as err:  # noqa: BLE001
        return {"ok": False, "error": f"unexpected `gh release view` output: {error_message(err)}"}
    if state_path:
        write_odd_state(state_path, {**read_odd_state(state_path), "update": {"checkedAt": t, "repo": repo, "version": version, "assets": assets}})
    return {"ok": True, "version": version, "assets": assets}


def _parse_checksums(raw: str) -> dict[str, str]:
    """`<sha256>  <filename>` lines (sha256sum format; a leading `*` marks binary mode)."""
    m: dict[str, str] = {}
    for line in raw.split("\n"):
        g = re.match(r"^([0-9a-fA-F]{64}) [ *]?(.+?)\s*$", line)
        if g:
            m[g.group(2)] = g.group(1).lower()
    return m


def download_release(runner: McpRunner, repo: str, version: str, dest_dir: str, env: Mapping[str, str | None] | None = None) -> dict[str, Any]:
    """Downloads payload tarball, wheel and checksums.txt and verifies the tarball and the wheel against checksums.txt. A mismatch or a missing entry is fatal.
    Returns `{ok: True, tarball, wheel, checksums}` or `{ok: False, error}`."""
    try:
        assert_version(version)
    except ValueError as err:
        return {"ok": False, "error": str(err)}
    tar_name, whl_name = payload_asset(version), wheel_asset(version)
    r = _run(runner, "gh", ["release", "download", release_tag(version), "--repo", repo, "-p", tar_name, "-p", whl_name, "-p", CHECKSUMS_ASSET, "-D", dest_dir], env)
    if r.code != 0:
        return {"ok": False, "error": f"download of {release_tag(version)} failed: {_text(r)}"}
    checksums = os.path.join(dest_dir, CHECKSUMS_ASSET)
    try:
        with open(checksums, encoding="utf-8") as f:
            sums = _parse_checksums(f.read())
    except OSError as err:
        return {"ok": False, "error": f"cannot read {CHECKSUMS_ASSET}: {error_message(err)}"}
    for name in (tar_name, whl_name):
        expected = sums.get(name)
        if not expected:
            return {"ok": False, "error": f"no checksum entry for {name} in {CHECKSUMS_ASSET}"}
        try:
            with open(os.path.join(dest_dir, name), "rb") as f:
                actual = sha256(f.read())
        except OSError as err:
            return {"ok": False, "error": f"cannot read {name}: {error_message(err)}"}
        if actual != expected:
            return {"ok": False, "error": f"checksum mismatch for {name}"}
    return {"ok": True, "tarball": os.path.join(dest_dir, tar_name), "wheel": os.path.join(dest_dir, whl_name), "checksums": checksums}


def _find_symlink(d: str) -> str | None:
    for e in sorted(os.scandir(d), key=lambda e: e.name):
        if e.is_symlink():
            return e.path
        if e.is_dir(follow_symlinks=False) and (inner := _find_symlink(e.path)):
            return inner
    return None


def extract_payload(runner: McpRunner, tarball: str, dest_dir: str, env: Mapping[str, str | None] | None = None) -> dict[str, Any]:
    """Lists the archive first and refuses absolute paths, `..` entries and more than one top-level dir; then extracts with system tar.
    Returns `{ok: True, root}` or `{ok: False, error}`."""
    lst = _run(runner, "tar", ["-tzf", tarball], env)
    if lst.code != 0:
        return {"ok": False, "error": f"cannot list {tarball}: {_text(lst)}"}
    entries = [e for e in (x.removesuffix("\r") for x in lst.stdout.split("\n")) if e != ""]
    if not entries:
        return {"ok": False, "error": "payload archive is empty"}
    tops: list[str] = []
    for e in entries:
        segs = e.split("/")
        if e.startswith("/") or re.match(r"[A-Za-z]:", e) or ".." in segs:
            return {"ok": False, "error": f"unsafe path in payload archive: {js_stringify(e)}"}
        first = next((s for s in segs if s not in ("", ".")), None)
        if first and first not in tops:
            tops.append(first)
    if len(tops) != 1:
        return {"ok": False, "error": "payload archive must have exactly one top-level directory"}
    # Verbose listing (BSD and GNU formats differ): a link shows as type `l`/`h` in the mode column, ` -> ` or ` link to `.
    v = _run(runner, "tar", ["-tvzf", tarball], env)
    if v.code != 0:
        return {"ok": False, "error": f"cannot list {tarball}: {_text(v)}"}
    for line in (x.removesuffix("\r") for x in v.stdout.split("\n")):
        if line[:1] in ("l", "h") or " -> " in line or " link to " in line:
            return {"ok": False, "error": f"payload archive contains a link: {js_stringify(line.strip())}"}
    try:
        os.makedirs(dest_dir, exist_ok=True)
    except OSError as err:
        return {"ok": False, "error": error_message(err)}
    x = _run(runner, "tar", ["-xzf", tarball, "-C", dest_dir], env)
    if x.code != 0:
        return {"ok": False, "error": f"extraction failed: {_text(x)}"}
    link = _find_symlink(dest_dir)
    if link:
        return {"ok": False, "error": f"extracted payload contains a symlink: {link}"}
    return {"ok": True, "root": os.path.join(dest_dir, tops[0])}


@dataclass
class UpdateResult:
    status: str  # updated | up-to-date | dry-run | check-failed | failed
    from_: str | None
    to: str | None = None
    error: str | None = None
    #: Planned or executed steps, for the TUI and --dry-run.
    steps: list[str] | None = None
    rolled_back: bool | None = None
    warnings: list[str] | None = None
    install: RunInstallResult | None = None


def _venv_run(runner: McpRunner, env: Mapping[str, str | None] | None) -> Callable[[Any], None]:
    """Adapts the injected runner to payload's `Runner` (raises on a non-zero exit), so `uv` goes through the same fake in tests."""

    def run(cmd: Any) -> None:
        r = _run(runner, cmd[0], list(cmd[1:]), env)
        if r.code != 0:
            raise RuntimeError(f"{cmd[0]} {cmd[1] if len(cmd) > 1 else ''} failed: {_text(r)}")

    return run


def _reinstall_from(paths: InstallPaths, version: str, selection: ModelSelection) -> list[str]:
    """Flips `current` to an already staged `versions/<version>` and re-runs the file install from it. The version dir is never restaged:
    a v9 version (dist/, no venv) must survive intact, and a v10 one keeps its venv."""
    switch_current(paths, version)
    write_profile_state(paths.data_dir, selection)
    plan = plan_install_files(paths, selection, odd_version=version)
    apply_install_files(paths, plan)
    return plan.warnings


def run_update(
    runner: McpRunner, env: Mapping[str, str | None], paths: InstallPaths, selection: ModelSelection,
    force: bool = False, dry_run: bool = False, now: Callable[[], float] | None = None,
) -> UpdateResult:
    """Check, download to a temp dir under odd_home, verify, extract, stage the new version with its venv, flip `current`, install files.
    A failure after the download restores the previous version."""
    frm = active_version(paths)
    latest = check_latest(runner, env, state_path=os.path.join(paths.odd_home, "settings-state.json"), force=True, now=now)
    if not latest["ok"]:
        return UpdateResult("check-failed", frm, error=latest["error"])
    to = latest["version"]
    if not force and frm is not None and compare_versions(to, frm) <= 0:
        return UpdateResult("up-to-date", frm, to)
    repo = release_repo(env)
    steps = [
        f"gh release download {release_tag(to)} --repo {repo}",
        f"verify sha256 of {payload_asset(to)} and {wheel_asset(to)} against {CHECKSUMS_ASSET}",
        f"extract {payload_asset(to)}",
        f"stage versions/{to} with its venv from {wheel_asset(to)} and point current at it",
        "install files into the Claude config dir",
    ]
    if dry_run:
        return UpdateResult("dry-run", frm, to, steps=steps)

    os.makedirs(paths.odd_home, exist_ok=True)
    work = tempfile.mkdtemp(prefix=".update-", dir=paths.odd_home)
    new_dir = os.path.join(paths.versions_dir, to)
    existed = os.path.exists(new_dir)
    try:
        dl = download_release(runner, repo, to, os.path.join(work, "dl"), env)
        if not dl["ok"]:
            return UpdateResult("failed", frm, to, dl["error"], steps)
        ex = extract_payload(runner, dl["tarball"], os.path.join(work, "src"), env)
        if not ex["ok"]:
            return UpdateResult("failed", frm, to, ex["error"], steps)
        try:
            install = run_install(InstallOptions(paths, ex["root"], to, selection, VenvSpec(wheel=dl["wheel"], run=_venv_run(runner, env))))
            return UpdateResult("updated", frm, to, steps=steps, warnings=install.warnings, install=install)
        except Exception as err:  # noqa: BLE001
            rb = _restore_previous(paths, selection, frm)
            if rb is None and not existed:
                shutil.rmtree(new_dir, ignore_errors=True)  # a half-staged new version must not linger next to the intact previous one
            return UpdateResult("failed", frm, to, error_message(err), steps, rb is None, None if rb is None else [f"rollback failed: {rb}"])
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _restore_previous(paths: InstallPaths, selection: ModelSelection, previous: str | None) -> str | None:
    """None on success, else the error text."""
    if previous is None:
        return "there was no previous version"
    try:
        _reinstall_from(paths, previous, selection)
        return None
    except Exception as err:  # noqa: BLE001
        return error_message(err)


@dataclass
class RollbackResult:
    ok: bool
    from_: str | None
    to: str | None = None
    error: str | None = None
    warnings: list[str] = field(default_factory=list)


def rollback(paths: InstallPaths, selection: ModelSelection, to: str | None = None) -> RollbackResult:
    """Points `current` at the previous (or the given) installed version and re-runs the file install from it. A v9 target (dist/, no venv) is accepted."""
    frm = active_version(paths)
    versions = list_versions(paths)
    if to is None:
        i = versions.index(frm) if frm in versions else -1
        if i <= 0:
            return RollbackResult(False, frm, error="no previous version is installed")
        to = versions[i - 1]
    else:
        try:
            assert_version(to)
        except ValueError as err:
            return RollbackResult(False, frm, error=str(err))
        if to not in versions:
            return RollbackResult(False, frm, error=f"version {to} is not installed (installed: {', '.join(versions) or 'none'})")
    if to == frm:
        return RollbackResult(False, frm, to, f"version {to} is already current")
    try:
        return RollbackResult(True, frm, to, warnings=_reinstall_from(paths, to, selection))
    except Exception as err:  # noqa: BLE001
        if frm is not None and os.path.exists(os.path.join(paths.versions_dir, frm)):
            try:
                switch_current(paths, frm)
            except Exception:  # noqa: BLE001
                pass  # keep the original error
        return RollbackResult(False, frm, to, error_message(err))
