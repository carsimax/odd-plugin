"""Ownership ledger (port of v9 installer/manifest.ts): which files under the Claude dir this installer wrote, with the hash it wrote.
Manifest and ModelSelection stay plain JSON-shaped dicts so the file is byte-compatible with v9 (schema version 1)."""
import hashlib
import os
import re
from datetime import datetime, timezone
from typing import NotRequired, TypedDict

from ..lib.js import js_json_loads, js_stringify
from ..lib.state import atomic_write_file

MANIFEST_VERSION = 1


class ModelSelection(TypedDict):
    profile: str
    #: Agent role (e.g. `odd-worker`) -> model alias, for every role in PROFILE_ROLES.
    roles: dict[str, str]


class Manifest(TypedDict):
    version: int
    oddVersion: str
    installedAt: str
    #: Path relative to the Claude dir (posix separators) -> sha256 hex of the installed content.
    files: dict[str, str]
    #: CLAUDE.md block id -> sha256 hex of the normalized inner text we wrote. Absent in manifests from before managed blocks.
    blocks: NotRequired[dict[str, str]]
    models: ModelSelection


def sha256(data: bytes | str) -> str:
    # JS encodes a lone surrogate as U+FFFD.
    b = data if isinstance(data, bytes) else re.sub(r"[\ud800-\udfff]", "�", data).encode("utf-8")
    return hashlib.sha256(b).hexdigest()


def iso_now() -> str:
    """`new Date().toISOString()`."""
    t = datetime.now(timezone.utc)
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"


def read_manifest(path: str) -> Manifest | None:
    """None when absent. A present but unreadable ledger raises: guessing could overwrite or delete user files."""
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            raw = js_json_loads(f.read())
    except Exception:
        raise ValueError(f"manifest {path} is not valid JSON; fix or remove it before continuing") from None
    # JS `typeof x === "object"` is true for arrays too.
    obj = (dict, list)
    v = raw.get("version") if isinstance(raw, dict) else None
    if (
        not isinstance(raw, dict)
        or isinstance(v, bool) or not isinstance(v, (int, float)) or v != MANIFEST_VERSION
        or not isinstance(raw.get("files"), obj)
        or ("blocks" in raw and not isinstance(raw["blocks"], obj))
    ):
        raise ValueError(f"manifest {path} has an unsupported shape; fix or remove it before continuing")
    return raw  # type: ignore[return-value]


def write_manifest(path: str, manifest: Manifest) -> None:
    atomic_write_file(path, js_stringify(manifest, 2) + "\n", 0o644)
