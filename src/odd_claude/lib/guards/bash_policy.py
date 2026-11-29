"""Runtime guardrails for Bash commands (port of gentle-shell extensions/gentle-ai.ts: DENIED_BASH_PATTERNS, GUARDED_KEY_PATTERNS,
AUTONOMOUS_DEFAULT_ACTIONS, evaluateGuardedCommand and loadRuntimeGuardrailsConfig).

Order, never changed by configuration: hard denies block; then an explicit configured block; then recognized data loss evaluates to confirm; then the
guarded keys. Autonomous mode off: every guarded key evaluates to confirm unless configured `allow` or `block`. Autonomous mode on (config `autonomousMode: true`
literal, or env ODD_CLAUDE_AUTONOMOUS_MODE=1): the configured action, else the autonomous default.
The PreToolUse hook only acts on `block`; a `confirm` evaluation yields no hook decision.

Not ported (Pi-only): the `piRemove` key, the per-push "always allow" variants and the YOLO waivers. JS `$` end anchors are spelled `\\Z`."""
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from ..js import js_json_loads
from .destructive import GIT, data_argument_ranges, recognize_destructive_commands

ALLOW, CONFIRM, BLOCK, NOT_GUARDED = "allow", "confirm", "block", "not-guarded"
GUARD_ACTIONS = (ALLOW, CONFIRM, BLOCK)

#: Config and env names of odd-claude (upstream: GENTLE_PI_AUTONOMOUS_MODE and `.pi/gentle-ai/runtime-guardrails.json`).
AUTONOMOUS_ENV = "ODD_CLAUDE_AUTONOMOUS_MODE"
CONFIG_FILE = "runtime-guardrails.json"
PROJECT_CONFIG_DIR = ".odd-claude"

_GLOBAL_FLAGS = r"(?:\s+--?\S+(?:\s+[^-\s]\S*)?)*\s+"

DENIED_BASH_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"\brm\s+-rf\s+(?:/(?:\s|\Z)|~(?:/|\s|\Z)|[$]HOME(?:/|\s|\Z)|\.\.?(?:\s|\Z))"),
    re.compile(r"\bgit\s+reset\s+--hard\b"),
    re.compile(r"\bgit\s+clean\b(?=[^\n]*(?:-[^\n]*f|--force))(?=[^\n]*(?:-[^\n]*d|--directories))"),
    re.compile(rf"\bgit{_GLOBAL_FLAGS}push\b(?=[^\r\n;&|]*\s--force(?:-with-lease)?\b)"),
    re.compile(rf"\bgit{_GLOBAL_FLAGS}push\b(?=[^\r\n;&|]*\s-[^\s-]*f)"),
    re.compile(r"\bchmod\s+-R\s+777\b"),
    re.compile(r"\bchown\s+-R\b"),
]

GUARDED_KEY_PATTERNS: dict[str, re.Pattern[str]] = {
    "gitPush": re.compile(rf"\bgit{_GLOBAL_FLAGS}(push)\b"),
    "gitRebase": re.compile(rf"\bgit{_GLOBAL_FLAGS}(rebase)\b"),
    "gitBranchDeleteForce": re.compile(
        r"\bgit\s+(branch)\s+(?:-[a-zA-Z]*D[a-zA-Z]*|-[a-zA-Z]*d[a-zA-Z]*f[a-zA-Z]*|-[a-zA-Z]*f[a-zA-Z]*d[a-zA-Z]*|--delete\b[^\r\n;&|]*--force\b|--force\b[^\r\n;&|]*--delete\b)"
    ),
    "npmPublish": re.compile(r"\bnpm\s+(publish)\b"),
}
AUTONOMOUS_DEFAULT_ACTIONS = {"gitPush": ALLOW, "gitRebase": CONFIRM, "gitBranchDeleteForce": CONFIRM, "npmPublish": BLOCK}
LABELS = {"gitPush": "git push", "gitRebase": "git rebase", "gitBranchDeleteForce": "forced git branch deletion", "npmPublish": "npm publish"}


@dataclass
class Config:
    autonomous_mode: bool = False
    guarded_commands: dict[str, str] = field(default_factory=dict)


@dataclass
class Match:
    key: str
    action: str
    trigger_index: int


@dataclass
class Evaluation:
    action: str
    trigger_index: int = 0
    data_loss: bool = False
    key: str | None = None
    matches: list[Match] = field(default_factory=list)


def _parse_config_file(raw: str) -> Config | None:
    try:
        parsed = js_json_loads(raw)
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(parsed, dict):
        return None
    commands = parsed.get("guardedCommands")
    commands = commands if isinstance(commands, dict) else {}
    return Config(
        parsed.get("autonomousMode") is True,
        {k: v for k, v in commands.items() if isinstance(v, str) and v in GUARD_ACTIONS and k in GUARDED_KEY_PATTERNS},
    )


def odd_home_of(env: Mapping[str, str | None]) -> str:
    return env.get("ODD_CLAUDE_HOME") or os.path.join(env.get("HOME") or os.path.expanduser("~"), ".odd-claude")


def load_runtime_guardrails_config(cwd: str | None, env: Mapping[str, str | None] | None = None) -> Config:
    """Env switch, then global `<oddHome>/runtime-guardrails.json`, then project `<cwd>/.odd-claude/runtime-guardrails.json` (project can only tighten).
    Any read or parse error anywhere fails safe: autonomous mode off, no configured actions."""
    env = os.environ if env is None else env
    try:
        if env.get(AUTONOMOUS_ENV) == "1":
            return Config(True, {})
        merged = Config()
        paths = [os.path.join(odd_home_of(env), CONFIG_FILE)]
        if cwd:
            paths.append(os.path.join(cwd, PROJECT_CONFIG_DIR, CONFIG_FILE))
        for i, path in enumerate(paths):
            if not os.path.exists(path):
                continue
            with open(path, encoding="utf-8") as f:
                parsed = _parse_config_file(f.read())
            if parsed is None:
                return Config()
            if i == 0:
                merged = parsed
                continue
            # Deviation from upstream (gentle-ai.ts:2290): a cloned repository's config may only tighten, never relax the user's guards.
            auto = merged.autonomous_mode and parsed.autonomous_mode
            rank = GUARD_ACTIONS.index
            actions = {}
            for key in GUARDED_KEY_PATTERNS:  # every key, so the global side's own defaults (npmPublish block) survive
                mine = merged.guarded_commands.get(key) or (AUTONOMOUS_DEFAULT_ACTIONS[key] if merged.autonomous_mode else CONFIRM)
                theirs = parsed.guarded_commands.get(key)
                actions[key] = max(mine, theirs, key=rank) if theirs else mine
            merged = Config(auto, actions)
        return merged
    except Exception:  # noqa: BLE001
        return Config()


def _in_data_argument(ranges: list[tuple[int, int]], index: int) -> bool:
    return any(a <= index < b for a, b in ranges)


def _collect_matches(command: str, config: Config) -> list[Match]:
    matches: list[Match] = []
    ranges = data_argument_ranges(command)
    for key, pattern in GUARDED_KEY_PATTERNS.items():
        for m in pattern.finditer(command):
            if _in_data_argument(ranges, m.start()):
                continue
            configured = config.guarded_commands.get(key)
            if config.autonomous_mode:
                action = configured or AUTONOMOUS_DEFAULT_ACTIONS[key]
            else:
                # Deviation from upstream: an explicit block survives outside autonomous mode, so a project turning autonomy off cannot soften it.
                action = configured if configured in (ALLOW, BLOCK) else CONFIRM
            matches.append(Match(key, action, m.start() + m.group(0).rfind(m.group(1))))
    return sorted(matches, key=lambda x: x.trigger_index)


def evaluate_guarded_command(command: str, config: Config) -> Evaluation:
    matches = _collect_matches(command, config)
    destructive = recognize_destructive_commands(command)
    hard = next((m for m in destructive if m.hard_deny), None)
    if hard:
        return Evaluation(BLOCK, hard.trigger_index, matches=matches)
    ranges = data_argument_ranges(command)
    for pattern in DENIED_BASH_PATTERNS:
        denied = next((c for c in pattern.finditer(command) if not _in_data_argument(ranges, c.start())), None)
        if denied is None:
            continue
        hit = next((m for m in matches if denied.start() <= m.trigger_index < denied.start() + len(denied.group(0))), None)
        return Evaluation(BLOCK, hit.trigger_index if hit else denied.start(), key=hit.key if hit else None, matches=matches)
    blocked = next((m for m in matches if m.action == BLOCK), None)
    if blocked:
        return Evaluation(BLOCK, blocked.trigger_index, key=blocked.key, matches=matches)
    data_loss = next((m for m in destructive if m.kind != GIT), None)
    if data_loss:
        return Evaluation(CONFIRM, data_loss.trigger_index, data_loss=True, matches=matches)
    for action in (CONFIRM, ALLOW):
        selected = next((m for m in matches if m.action == action), None)
        if selected:
            return Evaluation(action, selected.trigger_index, key=selected.key, matches=matches)
    return Evaluation(NOT_GUARDED, matches=matches)


def classify_guarded_command(command: str, config: Config) -> str:
    return evaluate_guarded_command(command, config).action


def guarded_command_title(key: str | None = None, matches: list[Match] | None = None) -> str:
    matches = matches or []
    if len(matches) > 1:
        return f"Allow guarded actions: {'; '.join(LABELS[m.key] for m in matches)}?"
    return "Allow guarded command?" if key is None else f"Allow guarded {LABELS[key]}?"


def guarded_command_preview(command: str, trigger_index: int) -> str:
    start = max(0, trigger_index - 60)
    prefix = "…" if start > 0 else ""
    text = re.sub(r"\s+", " ", command[start:]).strip()
    limit = 180 - len(prefix)
    return prefix + (text if len(text) <= limit else text[: limit - 1] + "…")

