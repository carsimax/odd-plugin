"""The single `odd-claude` console entrypoint: `odd-claude <command> [args...]` forwards the remaining argv to the command module's own `main`
(each `python -m odd_claude.cli.<name>` keeps working). Modules are imported lazily, so a command never pays for the others."""
import importlib
import sys

from ..lib.system import CliResult, run_main

#: command -> module
COMMANDS = {
    "background-subagents": "odd_claude.cli.background_subagents",
    "codegraph-trust": "odd_claude.cli.codegraph_trust",
    "codegraph-warm": "odd_claude.cli.codegraph_warm",
    "coordinator": "odd_claude.cli.coordinator",
    "doctor": "odd_claude.cli.doctor",
    "profiles": "odd_claude.cli.profiles",
    "retro": "odd_claude.cli.retro",
    "review-mode": "odd_claude.cli.review_mode",
    "scratch": "odd_claude.cli.scratch",
    "setup": "odd_claude.cli.setup",
    "skill-registry": "odd_claude.cli.skill_registry",
    "stats": "odd_claude.cli.stats",
    "status": "odd_claude.cli.status",
    "tasks": "odd_claude.cli.tasks",
    "hook": "odd_claude.hooks.run",  # hook <Event>
    "mcp": "odd_claude.mcp.review_server",  # mcp review
}
#: Internal commands, dispatched like COMMANDS but left out of USAGE (used by agents, not typed by users).
INTERNAL = {"scratch-copy": "odd_claude.cli.scratch_copy"}
#: Installer verbs, forwarded to `odd_claude.installer` (`status` stays the plugin status above; the installer's own is `python -m odd_claude.installer status`).
INSTALLER_VERBS = ("install", "update", "uninstall", "rollback", "models", "backups", "reapply")
USAGE = "usage: odd-claude <command> [args...]\ncommands: " + ", ".join([*COMMANDS, *(v for v in INSTALLER_VERBS if v not in COMMANDS)]) + "\nhook <Event> runs a hook; mcp review serves the review MCP server (stdio)."


def main() -> int:
    argv = sys.argv[1:]
    if argv and argv[0] not in ("-h", "--help", "help") and argv[0].startswith("-") or not argv and sys.stdin.isatty() and sys.stdout.isatty():
        from ..tui.main import main as tui_main  # no command (or flags only): the interactive installer, as in v9

        return tui_main(argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        sys.stdout.write(USAGE + "\n")
        return 0
    name, rest = argv[0], argv[1:]
    if name in INSTALLER_VERBS:
        from ..installer.bin import main as installer_main

        return installer_main([name, *rest])
    if name not in COMMANDS and name not in INTERNAL or (name == "mcp" and rest[:1] != ["review"]):
        sys.stderr.write(f"error: unknown command {' '.join(argv[:2]) if name == 'mcp' else name}\n{USAGE}\n")
        return 2
    sys.argv = [f"odd-claude {name}", *(rest[1:] if name == "mcp" else rest)]
    fn = importlib.import_module({**COMMANDS, **INTERNAL}[name]).main
    if name in ("hook", "mcp"):
        return fn()
    code = run_main("__main__", fn)  # same stdout/stderr/exit-code handling as `python -m`
    return 0 if code is None else code


if __name__ == "__main__":
    sys.exit(main())
