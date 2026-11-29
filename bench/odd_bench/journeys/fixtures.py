"""Subject-neutral repository fixtures: the same files for every subject, so a low/medium/high-risk change is one thing in the
journey vocabulary. How risky a subject finds each change is the subject's own classifier; these are the shapes both are asked about."""
import os
from typing import Any

from ..sandbox import Sandbox

# One tracked-or-staged file per tier: docs only (low), plain source (medium), an auth path (high). The contents are data written into the sandbox repo.
CHANGE: dict[str, dict[str, str]] = {
    "low": {"path": "README.md", "content": "# sandbox\nA second line of documentation.\n"},
    "medium": {"path": "src/util.ts", "content": "export const add = (a: number, b: number): number => a + b;\n"},
    "high": {"path": "src/auth/login.ts", "content": "export const login = (user: string): boolean => user.length > 0;\n"},
}
# A different high-risk file, for a workspace change next to a committed one.
EXTRA_WORKSPACE = {"path": "src/auth/session.ts", "content": "export const session = (token: string): boolean => token.length > 8;\n"}


def _write(sandbox: Sandbox, file: dict[str, str]) -> None:
    full = os.path.join(sandbox.repo, file["path"])
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as f:
        f.write(file["content"])


def apply_fixture(sandbox: Sandbox, fixture: dict[str, Any]) -> None:
    """Writes the fixture's change (staged, so it is part of the working-tree candidate); commits it when the placement is `committed`. Uncounted setup."""
    if fixture["change"] == "none":
        return
    _write(sandbox, CHANGE[fixture["change"]])
    sandbox.git(["add", "-A"])
    if fixture.get("placement") == "committed":
        sandbox.git(["commit", "-q", "-m", f"bench: {fixture['change']}-risk change"])
        if fixture.get("extraWorkspace"):
            _write(sandbox, EXTRA_WORKSPACE)
            sandbox.git(["add", "-A"])


def edited_file(fixture: dict[str, Any]) -> dict[str, str]:
    """The file a correction or drift edits: the workspace change under review (the extra one when a committed change sits under it)."""
    if fixture["change"] == "none":
        raise ValueError("the fixture has no change to edit")
    return EXTRA_WORKSPACE if fixture.get("extraWorkspace") is True else CHANGE[fixture["change"]]


def apply_edit(sandbox: Sandbox, fixture: dict[str, Any], edit: str) -> None:
    """Applies an edit between steps (`fix`, `drift`). `noop` leaves the repository as it is."""
    if edit == "noop":
        return
    f = edited_file(fixture)
    _write(sandbox, {"path": f["path"], "content": f"{f['content']}// bench: {'corrected' if edit == 'fix' else 'drifted'}\n"})
