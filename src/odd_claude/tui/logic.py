"""Pure state helpers for the screens (port of tui/src/logic.ts), so they are tested without a terminal."""
from collections.abc import Mapping, Sequence
from typing import Any

from ..installer.manifest import ModelSelection
from ..installer.models import default_selection
from ..lib.profiles import CUSTOM_PROFILE, PRESET_NAMES, PROFILE_MODELS, PROFILE_ROLES

PROFILES: list[str] = [*PRESET_NAMES, CUSTOM_PROFILE]


def profile_of(roles: Mapping[str, str]) -> str:
    """The profile whose preset has exactly these roles, else custom."""
    for p in PRESET_NAMES:
        preset = default_selection(p)["roles"]
        if all(preset[r] == roles.get(r) for r in PROFILE_ROLES):
            return p
    return CUSTOM_PROFILE


def pick_profile(profile: str, current: ModelSelection) -> ModelSelection:
    """Choosing a preset replaces every role; choosing custom keeps the current roles."""
    return {"profile": profile, "roles": dict(current["roles"])} if profile == CUSTOM_PROFILE else default_selection(profile)


def cycle_role(selection: ModelSelection, role: str, direction: int) -> ModelSelection:
    """Cycles one role through haiku -> sonnet -> opus; the profile follows (a preset again when the roles match one)."""
    models = list(PROFILE_MODELS)
    i = models.index(selection["roles"][role]) if selection["roles"].get(role) in models else -1
    roles = {**selection["roles"], role: models[(i + direction) % len(models)]}
    return {"profile": profile_of(roles), "roles": roles}


def role_label(role: str) -> str:
    """Short role name for display: `odd-review-risk` -> `review-risk`."""
    return role.removeprefix("odd-")


def profile_summary(selection: ModelSelection) -> str:
    """"haiku x1, sonnet x6, opus x3" for the profile list."""
    values = list(selection["roles"].values())
    return ", ".join(f"{m} x{values.count(m)}" for m in PROFILE_MODELS if m in values)


def builtin_selection(builtins: Sequence[Mapping[str, Any]], disabled: set[str]) -> dict[str, Any]:
    """The ids the user left checked, as the extras builtin selection: all, none (keep) or a subset. Protected ones never count."""
    free = [b for b in builtins if not b["protected"]]
    ids = [b["id"] for b in free if b["id"] in disabled]
    if not ids:
        return {"mode": "keep"}
    return {"mode": "all"} if len(ids) == len(free) else {"mode": "subset", "ids": ids}
