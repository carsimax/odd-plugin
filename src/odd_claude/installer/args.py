"""Command line of the installer: subcommands, flag specs (the single source for parsing and for --help) and the mapping from flags to the options the flows take
(port of v9 installer/args.ts). Every TUI choice has a flag here."""
from dataclasses import dataclass, field

from ..lib.js import js_stringify
from ..lib.profiles import CUSTOM_PROFILE, PROFILE_ROLES
from .extras import ExtrasOptions
from .manifest import ModelSelection
from .models import build_selection

COMMANDS = ("install", "update", "uninstall", "rollback", "models", "backups", "status")
#: Run by `update` from the newly staged version; accepted by the parser and listed in --help after the COMMANDS.
INTERNAL_COMMANDS = ("reapply",)


@dataclass(frozen=True)
class FlagSpec:
    name: str
    description: str
    #: Placeholder shown in the help; None for boolean flags.
    value: str | None = None
    repeatable: bool = False


FLAG_SPECS: tuple[FlagSpec, ...] = (
    FlagSpec("source", "install from a local checkout (the repository root with pyproject.toml) instead of the latest GitHub release", "<dir>"),
    FlagSpec("profile", "model preset for the agents (default: the stored one, balanced on a fresh install)", "balanced|economy|max|custom"),
    FlagSpec("model", "override one agent, e.g. worker=opus (roles: odd-<name> or <name>; models: haiku, sonnet, opus); makes the profile custom", "<role>=<model>", True),
    FlagSpec("dry-run", "show what would change; writes nothing and mutates nothing"),
    FlagSpec("yes", "non-interactive: accept the defaults and confirm the dependency installs"),
    FlagSpec("no-deps", "do not install Engram or codegraph"),
    FlagSpec("no-statusline", "do not install the status line"),
    FlagSpec("keep-claude-ai-connectors", "do not disable the claude.ai connectors (disableClaudeAiConnectors)"),
    FlagSpec("keep-claude-ai-skills", "do not disable the claude.ai skills sync (syncClaudeAiSkills)"),
    FlagSpec("keep-claude-ai-plugins", "do not disable the claude.ai plugins sync (syncClaudeAiPlugins)"),
    FlagSpec("keep-builtin-plugins", "do not disable any @builtin plugin"),
    FlagSpec("disable-builtin", "disable only this @builtin plugin (repeatable); default: all discovered, protected ones excepted", "<id>", True),
    FlagSpec("purge", "uninstall: also delete the data dir and the backups"),
    FlagSpec("force", "update: skip the 6h cache of the release check and reinstall the same version"),
    FlagSpec("to", "rollback: target an installed version (default: the previous one)", "<version>"),
    FlagSpec("restore", "backups: restore the backup with this id", "<id>"),
    FlagSpec("json", "machine-readable output (one JSON document)"),
    FlagSpec("help", "show this help"),
    FlagSpec("version", "show the version"),
)


@dataclass
class ParsedArgs:
    #: None: start the TUI (or print the usage without a TTY).
    command: str | None = None
    source: str | None = None
    profile: str | None = None
    #: Raw `<role>=<model>` strings, validated by selection_from_args.
    models: list[str] = field(default_factory=list)
    dry_run: bool = False
    yes: bool = False
    deps: bool = True
    status_line: bool = True
    claude_ai: dict[str, bool] = field(default_factory=lambda: {"connectors": True, "skills": True, "plugins": True})
    keep_builtin: bool = False
    disable_builtin: list[str] = field(default_factory=list)
    purge: bool = False
    force: bool = False
    to: str | None = None
    restore: str | None = None
    json: bool = False
    help: bool = False
    version: bool = False


@dataclass
class ParseResult:
    ok: bool
    args: ParsedArgs | None = None
    error: str | None = None


def _fail(error: str) -> ParseResult:
    return ParseResult(False, error=error)


def parse_args(argv: list[str]) -> ParseResult:
    a = ParsedArgs()
    specs = {f.name: f for f in FLAG_SPECS}
    i = 0
    while i < len(argv):
        tok = argv[i]
        i += 1
        if tok == "-h":
            a.help = True
            continue
        if not tok.startswith("--"):
            if a.command is not None:
                return _fail(f"unexpected argument {tok}")
            if tok not in (*COMMANDS, *INTERNAL_COMMANDS):
                return _fail(f"unknown command {tok}")
            a.command = tok
            continue
        eq = tok.find("=")
        name = tok[2:] if eq == -1 else tok[2:eq]
        spec = specs.get(name)
        if spec is None:
            return _fail(f"unknown flag --{name}")
        value: str | None = None
        if spec.value:
            if eq != -1:
                value = tok[eq + 1:]
            else:
                value = argv[i] if i < len(argv) else None
                i += 1
            if value is None or (eq == -1 and value.startswith("--")):
                return _fail(f"--{name} requires a value")
        elif eq != -1:
            return _fail(f"--{name} does not take a value")
        if name == "source":
            a.source = value
        elif name == "profile":
            a.profile = value
        elif name == "model":
            a.models.append(value)  # type: ignore[arg-type]
        elif name == "dry-run":
            a.dry_run = True
        elif name == "yes":
            a.yes = True
        elif name == "no-deps":
            a.deps = False
        elif name == "no-statusline":
            a.status_line = False
        elif name in ("keep-claude-ai-connectors", "keep-claude-ai-skills", "keep-claude-ai-plugins"):
            a.claude_ai[name.removeprefix("keep-claude-ai-")] = False
        elif name == "keep-builtin-plugins":
            a.keep_builtin = True
        elif name == "disable-builtin":
            a.disable_builtin.append(value)  # type: ignore[arg-type]
        elif name == "purge":
            a.purge = True
        elif name == "force":
            a.force = True
        elif name == "to":
            a.to = value
        elif name == "restore":
            a.restore = value
        elif name == "json":
            a.json = True
        elif name == "help":
            a.help = True
        elif name == "version":
            a.version = True
    return ParseResult(True, a)


def selection_from_args(a: ParsedArgs) -> ModelSelection | None:
    """`--profile` and `--model` as a validated selection; None when neither is given. Raises ValueError with the available values."""
    if a.profile is None and not a.models:
        return None
    overrides: dict[str, str] = {}
    for m in a.models:
        eq = m.find("=")
        if eq <= 0 or eq == len(m) - 1:
            raise ValueError(f"--model expects <role>=<model>, got {js_stringify(m)}")
        raw = m[:eq]
        known = raw in PROFILE_ROLES or f"odd-{raw}" in PROFILE_ROLES
        role = (raw if raw.startswith("odd-") else f"odd-{raw}") if known else raw
        overrides[role] = m[eq + 1:]
    return build_selection(a.profile if a.profile is not None else "balanced", overrides)


def extras_from_args(a: ParsedArgs) -> ExtrasOptions:
    builtin = {"mode": "keep"} if a.keep_builtin else {"mode": "subset", "ids": list(a.disable_builtin)} if a.disable_builtin else {"mode": "all"}
    return ExtrasOptions(status_line=a.status_line, claude_ai=dict(a.claude_ai), builtin=builtin)


_COMMAND_HELP = {
    "install": "install odd-claude globally (files, models, hooks, output style, MCP, extras, dependencies)",
    "update": "update from the latest GitHub release (keeps models and extras)",
    "uninstall": "remove what odd-claude installed and restore your previous settings",
    "rollback": "switch back to the previous installed version",
    "models": "apply a model selection (--profile / --model) to the installed version",
    "backups": "list the backups, or restore one with --restore <id>",
    "status": "show the detected environment and the installed version",
}


def usage() -> str:
    lines = ["Usage: odd-claude [command] [flags]", "", "Without a command it opens the interactive installer (needs a terminal).", "", "Commands:"]
    lines.extend(f"  {c.ljust(10)} {_COMMAND_HELP[c]}" for c in COMMANDS)
    lines.append(f"  {'reapply'.ljust(10)} re-apply hooks, MCP servers and extras from the installed version (run by update; safe to run by hand)")
    lines += ["", "Flags:"]
    for f in FLAG_SPECS:
        head = f"--{f.name}{f' {f.value}' if f.value else ''}"
        lines.append(f"  {head.ljust(40)} {f.description}{' (repeatable)' if f.repeatable else ''}")
    lines += ["", f"Profiles: balanced, economy, max, {CUSTOM_PROFILE}.", "Exit codes: 0 ok, 1 a step failed, 2 usage error."]
    return "\n".join(lines) + "\n"
