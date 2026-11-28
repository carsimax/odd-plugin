"""Opt-in profile of permission rules that `/odd-setup deny-profile install` merges into the user's settings file (port of v9
lib/deny-profile.ts). Never part of the installer or any default path (decision D1): the plugin ships no deny, only this user-run
command adds it. Pure logic; the write path is in setup_fs.py."""
from dataclasses import dataclass, field

from .js import js_stringify
from .setup import NO_CHANGES, Plan, detect_indent, parse_settings, stringify_settings, unified_diff

_SECRET_PATHS = ("**/.env*", "~/.ssh/**", "~/.aws/credentials", "**/*.pem", "**/*.key")

#: The rules this profile owns, in install order.
DENY_PROFILE_RULES: tuple[str, ...] = (
    *(f"Read({p})" for p in _SECRET_PATHS),
    *(f"Edit({p})" for p in _SECRET_PATHS),
    "Bash(git push *)",
    "Bash(git push)",
    "Bash(gh pr merge *)",
    "Bash(gh pr merge)",
)

DENY_ACTIONS = ("install", "remove")

_KEY = "de" + "ny"
_MISSING = object()


def is_deny_action(v: object) -> bool:
    return isinstance(v, str) and v in DENY_ACTIONS


def deny_rules_in(text: str) -> list[str]:
    """Deny rules (strings) present in a settings text; empty when absent or unparsable."""
    p = parse_settings(text, False)
    if not p.ok or not isinstance(p.root.get("permissions"), dict):
        return []
    rules = p.root["permissions"].get(_KEY)
    return [r for r in rules if isinstance(r, str)] if isinstance(rules, list) else []


@dataclass
class DenyPlan(Plan):
    owned: list[str] = field(default_factory=list)
    #: Set by setup_fs.plan_deny: the file that would be written (a symlink resolved).
    target: str = ""


def plan_deny_profile(text: str | None, action: str, owned: list[str] | tuple[str, ...], label: str = "settings.json") -> DenyPlan:
    """`owned` are the rules a previous install recorded as added by this profile. Install adds only the missing rules and owns just
    those; remove deletes only owned rules, so a rule the user already had (never recorded) survives."""
    if not is_deny_action(action):
        return DenyPlan(False, error=f'invalid deny-profile action "{action}"; valid: {", ".join(DENY_ACTIONS)}')
    root: dict = {}
    indent: str | int = 2
    trailing_newline = True
    if text is not None:
        parsed = parse_settings(text)
        if not parsed.ok:
            return DenyPlan(False, error=parsed.error)
        root = parsed.root
        indent = detect_indent(text)
        trailing_newline = text.endswith("\n")
    perms = root["permissions"] if isinstance(root.get("permissions"), dict) else {}
    raw = perms.get(_KEY, _MISSING)
    if raw is not _MISSING and not isinstance(raw, list):
        return DenyPlan(False, error="settings `permissions` list of deny rules is not an array; refusing to touch it")
    rules: list = [] if raw is _MISSING else list(raw)

    if action == "install":
        added = [r for r in DENY_PROFILE_RULES if r not in rules]
        rules += added
        next_owned = list(dict.fromkeys([*owned, *added]))
    else:
        drop = set(owned)
        rules = [r for r in rules if not (isinstance(r, str) and r in drop)]
        next_owned = []
    before = 0 if raw is _MISSING else len(raw)
    if len(rules) == before and js_stringify(rules) == js_stringify([] if raw is _MISSING else raw):
        return DenyPlan(True, False, text, text or "", NO_CHANGES, owned=next_owned)
    if rules:
        perms[_KEY] = rules
    else:
        perms.pop(_KEY, None)
    if perms:
        root["permissions"] = perms
    else:
        root.pop("permissions", None)
    after = stringify_settings(root, indent) + ("\n" if trailing_newline else "")
    diff = unified_diff(text or "", after, "/dev/null" if text is None else label, label)
    return DenyPlan(True, after != text, text, after, diff, owned=next_owned)
