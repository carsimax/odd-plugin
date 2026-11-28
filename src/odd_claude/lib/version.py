"""odd-claude version, read from the `pyproject.toml` of the install root (single source of truth); port of v9 lib/version.ts,
which read `package.json` (docs/contracts/test-mapping.md). shortcut: the default root assumes a source checkout (`<repo>/pyproject.toml`), upgrade when Phase 8.5 retires the TS tree."""
import tomllib
from pathlib import Path


def plugin_version(root: str | None = None) -> str:
    root_dir = Path(__file__).resolve().parents[3] if root is None else Path(root)
    with open(root_dir / "pyproject.toml", "rb") as f:
        version = tomllib.load(f).get("project", {}).get("version")
    if not isinstance(version, str):
        raise ValueError("pyproject.toml has no string `version`")
    return version
