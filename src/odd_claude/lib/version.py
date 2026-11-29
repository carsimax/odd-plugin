"""odd-claude version, read from the `pyproject.toml` of the install root (single source of truth); port of v9 lib/version.ts,
which read `package.json` (docs/contracts/test-mapping.md).
The default root is the source checkout; an installed wheel has no pyproject.toml, so it falls back to the installed package metadata."""
import tomllib
from importlib import metadata
from pathlib import Path


def plugin_version(root: str | None = None) -> str:
    root_dir = Path(__file__).resolve().parents[3] if root is None else Path(root)
    try:
        with open(root_dir / "pyproject.toml", "rb") as f:
            version = tomllib.load(f).get("project", {}).get("version")
    except FileNotFoundError:
        if root is not None:
            raise
        return metadata.version("odd-claude")
    if not isinstance(version, str):
        raise ValueError("pyproject.toml has no string `version`")
    return version
