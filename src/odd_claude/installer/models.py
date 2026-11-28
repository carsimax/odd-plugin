"""Per-agent model selection (port of v9 installer/models.ts). Defaults and persistence come from lib/profiles.py; nothing is duplicated here."""
import re
from collections.abc import Mapping, Sequence

from ..lib.js import js_stringify as _js
from ..lib.profiles import (
    CUSTOM_PROFILE, NATIVE_REVIEW_ROLES, PRESET_NAMES, PRESETS, PROFILE_MODELS, PROFILE_ROLES, read_profile, set_role, use_profile,
)
from ..lib.state import StateOptions
from .manifest import ModelSelection

ProfileChoice = str


def _preset_roles(name: str) -> dict[str, str]:
    return {role: PRESETS[name][role].model for role in PROFILE_ROLES}


def default_selection(profile: str = "balanced") -> ModelSelection:
    """A preset's selection (balanced by default); `custom` starts from balanced."""
    return {"profile": profile, "roles": _preset_roles("balanced" if profile == CUSTOM_PROFILE else profile)}


def build_selection(profile: str, overrides: Mapping[str, str] | None = None) -> ModelSelection:
    """Preset plus per-role overrides. Raises on an unknown profile, role or model. An override that changes a role turns a preset into `custom`."""
    if profile != CUSTOM_PROFILE and profile not in PRESET_NAMES:
        raise ValueError(f"invalid profile {_js(profile)}; available profiles: {', '.join([*PRESET_NAMES, CUSTOM_PROFILE])}")
    sel = default_selection(profile)
    for role, model in (overrides or {}).items():
        if role not in PROFILE_ROLES:
            raise ValueError(f"invalid role {_js(role)}; available roles: {', '.join(PROFILE_ROLES)}")
        if model not in PROFILE_MODELS:
            raise ValueError(f"invalid model {_js(model)}; available models: {', '.join(PROFILE_MODELS)}")
        if sel["roles"].get(role) != model:
            sel["roles"][role] = model
            sel["profile"] = CUSTOM_PROFILE
    return sel


def read_selection(data_dir: str) -> ModelSelection:
    """The selection currently persisted in the data dir (balanced when nothing valid is stored)."""
    p = read_profile(StateOptions(data_dir=data_dir))
    return {"profile": p.active, "roles": {role: p.routing[role].model for role in PROFILE_ROLES}}


def write_profile_state(data_dir: str, selection: ModelSelection) -> None:
    """Persists through the profiles state API so the SessionStart line matches the installed agent files."""
    opts = StateOptions(data_dir=data_dir)
    base = "balanced" if selection["profile"] == CUSTOM_PROFILE else selection["profile"]
    preset = _preset_roles(base)
    roles = selection["roles"]
    differing = [r for r in PROFILE_ROLES if roles.get(r) is not None and roles[r] != preset[r]]
    if selection["profile"] != CUSTOM_PROFILE and not differing:
        use_profile(selection["profile"], opts)
        return
    use_profile(base, opts)
    for role in PROFILE_ROLES if selection["profile"] == CUSTOM_PROFILE else differing:
        set_role(role, roles.get(role) or preset[role], PRESETS[base][role].effort, opts)


def agent_file_for_role(role: str) -> str:
    return f"{role}.md"


def role_coverage(agent_files: Sequence[str]) -> dict[str, list[str]]:
    """Roles routed by the profile that ship no agent file (always the native review roles) and agent files no role routes."""
    files = set(agent_files)
    roles = set(PROFILE_ROLES)
    return {
        "rolesWithoutAgentFile": [*[r for r in PROFILE_ROLES if agent_file_for_role(r) not in files], *NATIVE_REVIEW_ROLES],
        "unroutedAgentFiles": [f for f in agent_files if not f.endswith(".md") or f[:-3] not in roles],
    }


# JS line terminators: `.`, `^` and `$` of a multiline regex treat \r,   and   like \n.
_LT = "\n\r  "
_FRONT = re.compile(r"---(\r?\n)([\s\S]*?)(\r?\n)---(?=\r?\n|\Z)")


def _line(prefix: str) -> re.Pattern[str]:
    return re.compile(rf"(?:^|(?<=[{_LT}])){prefix}[^{_LT}]*(?=[{_LT}]|\Z)")


def _frontmatter(markdown: str) -> re.Match[str]:
    m = _FRONT.match(markdown)
    if not m:
        raise ValueError("agent file has no frontmatter")
    return m


def apply_agent_model(markdown: str, model: str) -> str:
    """Sets or replaces `model:` in the agent frontmatter, leaving every other byte untouched."""
    m = _frontmatter(markdown)
    eol, body = m.group(1), m.group(2)
    line = _line("model:")
    nxt = line.sub(lambda _: f"model: {model}", body, count=1) if line.search(body) else f"{body}{eol}model: {model}"
    return f"---{eol}{nxt}{m.group(3)}---{markdown[m.end():]}"


def role_effort(selection: ModelSelection, role: str) -> str | None:
    """The effort the profile gives a role (a `custom` selection starts from balanced, as write_profile_state does); None when it has none or the role's model is haiku (which never carries an effort)."""
    if selection["roles"].get(role) == "haiku":
        return None
    base = "balanced" if selection["profile"] == CUSTOM_PROFILE else selection["profile"]
    r = PRESETS[base].get(role)
    return r.effort if r else None


def apply_agent_effort(markdown: str, effort: str) -> str:
    """Sets or replaces `effort:` in the agent frontmatter (inserted right after `model:` when present), leaving every other byte untouched."""
    m = _frontmatter(markdown)
    eol, body = m.group(1), m.group(2)
    line, model = _line("effort:"), _line("model:")
    if line.search(body):
        nxt = line.sub(lambda _: f"effort: {effort}", body, count=1)
    elif model.search(body):
        nxt = model.sub(lambda mm: f"{mm.group(0).removesuffix(chr(13))}{eol}effort: {effort}", body, count=1)
    else:
        nxt = f"{body}{eol}effort: {effort}"
    return f"---{eol}{nxt}{m.group(3)}---{markdown[m.end():]}"
